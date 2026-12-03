"""Audit single-AP downlink mode, traffic and queue samples on the control time grid."""

from collections import defaultdict

from pon_experiment_io import require
from verify_c1_ap_observation import time_ns
from verify_c_phase import events


def audit_timeline(rows, run, packets, delivery, drops, initial_mode, switches, period_ns):
    end_ns = run["window_us"] * 1_000
    require(end_ns % period_ns == 0, "Timeline window must end on a control tick")
    identity = {key: run[key] for key in ("scenario", "seed", "policy")}
    bins = [defaultdict(int) for _ in range(end_ns // period_ns)]
    for packet, (arrival, size, *_rest) in packets.items():
        cohort = bins[arrival // period_ns]
        cohort["offered_bits"] += size * 8
        cohort["generated_packets"] += 1
        if packet in delivery:
            delivered = delivery[packet]
            cohort["cohort_delivered_packets"] += 1
            cohort["cohort_delay_ns"] += delivered - arrival
            if delivered < end_ns:
                bins[delivered // period_ns]["delivered_bits"] += size * 8
                bins[delivered // period_ns]["delivered_packets"] += 1
        elif drops[packet] < end_ns:
            bins[drops[packet] // period_ns]["dropped_packets"] += 1

    queue_samples = defaultdict(list)
    for row in events(rows, "WIFI_AP_OBSERVATION"):
        if row["direction"] == "DL":
            queue_samples[time_ns(row)].append(row)
    last_sample = max(queue_samples, default=-1)
    if 0 <= last_sample < end_ns:
        # A static-policy simulation can end before the window after its last MAC exchange.
        terminal = queue_samples[last_sample]
        require(last_sample >= max([packet[0] for packet in packets.values()] + list(delivery.values())
                                   + list(drops.values()), default=0)
                and len(terminal) == 4 and all(int(r["pending_packets"]) == int(r["inflight_packets"]) == 0
                                               for r in terminal),
                f"{identity}: observation ended with unfinished traffic")

    decision_rows = events(rows, "WIFI_AP_CA_DECISION") or events(rows, "WIFI_AP_MODE_DECISION")
    decisions = [dict(identity, **{
        key: value for key, value in row.items()
        if key not in {"t_us", "node", "sfu_id", "event", "policy"}
    }) for row in decision_rows if time_ns(row) <= end_ns]
    requests = {row["switch_id"]: row for row in decisions if row["action"] == "REQUESTED"}
    switch_rows = [dict(identity, switch_id=row["switch_id"], request_ns=int(row["request_ns"]),
                        start_ns=int(row["switch_start_ns"]), end_ns=time_ns(row),
                        from_mode=row["from_mode"], to_mode=row["to_mode"],
                        reason=requests.get(row["switch_id"], {}).get("reason", ""))
                   for row in events(rows, "WIFI_AP_SWITCH_END")]

    segments = []
    previous_end, mode = 0, initial_mode
    for switch in switches:
        start, end = switch["start_ns"], switch["finish_ns"]
        segments.extend(((previous_end, start, mode), (start, end, "SWITCH")))
        previous_end, mode = end, switch["target"]
    segments.append((previous_end, max(end_ns + 1, previous_end + 1), mode))

    result = []
    backlog = 0
    for index, counts in enumerate(bins):
        start, end = index * period_ns, (index + 1) * period_ns
        mode_ns = defaultdict(int)
        for left, right, mode in segments:
            mode_ns[mode] += max(0, min(end, right) - max(start, left))
        samples = queue_samples[last_sample] if 0 <= last_sample < end else queue_samples[end]
        require(len(samples) == 4 and sum(mode_ns.values()) == period_ns,
                f"{identity}: missing AP queue samples or incomplete mode timeline at {end}")
        backlog += counts["generated_packets"] - counts["delivered_packets"] - counts["dropped_packets"]
        result.append(dict(identity, start_ns=start, end_ns=end,
                           mode_end=next(mode for left, right, mode in segments if left <= end < right),
                           lcm_ns=mode_ns["LCM"], hcm_ns=mode_ns["HCM"], switch_ns=mode_ns["SWITCH"],
                           ap_queue_packets_end=sum(int(r["pending_packets"]) for r in samples),
                           ap_queue_bytes_end=sum(int(r["pending_bytes"]) for r in samples),
                           ap_head_wait_ns_end=max(int(r["head_wait_ns"]) for r in samples),
                           e2e_backlog_packets_end=backlog,
                           **{key: counts[key] for key in ("offered_bits", "delivered_bits", "generated_packets",
                                                          "delivered_packets", "dropped_packets",
                                                          "cohort_delivered_packets", "cohort_delay_ns")}))
    require(backlog == run["backlog_window"]
            and sum(r["delivered_packets"] for r in result) == run["delivered_window"]
            and sum(r["cohort_delivered_packets"] for r in result) == run["delivered_final"]
            and abs(100 * sum(r["hcm_ns"] for r in result) / end_ns - run["hcm_pct"]) <= 0.000051,
            f"{identity}: timeline does not reconcile with the whole run")
    return {"_initial_mode": initial_mode, "_timeline_rows": result,
            "_decision_rows": decisions, "_switch_rows": switch_rows}
