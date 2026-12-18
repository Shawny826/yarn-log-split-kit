# lnav 自定义格式

以下规则适用于修改 `lnav/yarn_app_log4j2.json` 中的日志识别配置。

- 自定义格式标识为 `yarn_app_log4j2`；正则从业务日志行提取时间戳、线程、logger、级别和消息体。[配置](../../lnav/yarn_app_log4j2.json#L3-L9)
- `level-field` 和 `body-field` 分别指向 `level` 与 `body`，配置中的 `sample` 提供了 INFO 和 WARN 示例行。[配置](../../lnav/yarn_app_log4j2.json#L11-L20)
