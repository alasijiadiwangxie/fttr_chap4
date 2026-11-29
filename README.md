# FTTR 光无线仿真基础版

`main` 是 FTTR 的 Java 离散事件仿真底座。它支持多 SFU、多 STA 的上下行业务，包含共享 PON、GIANT DBA 以及 Wi-Fi HE SU 和 EDCA。

使用 JDK 11+ 和 Maven 构建并运行双向用例。

```powershell
mvn package
java -jar target/fttr-chap4-0.1.0-SNAPSHOT.jar configs/pon-final-dba.properties
```

[光侧模型与配置](docs/pon/PON_DBA_Model.md) · [基线验收](docs/pon/PON_DBA_Final_Review.md)
