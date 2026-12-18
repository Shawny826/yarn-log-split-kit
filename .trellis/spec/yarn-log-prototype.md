# YARN 拆分原型

以下规则描述 `proto/yarnlog_split_proto.py` 当前实现，适用于阅读或修改该原型。

- `parse_segments` 以字节偏移定位分段，按 `LogLength` 切取内容，再检查紧随其后的 `End of LogType` 标记；长度或标记不匹配时抛出错误。[源码](../../proto/yarnlog_split_proto.py#L19-L47)
- `detect_role` 优先从存在的 `launch_container.sh` 识别 ApplicationMaster 和 `--executor-id`；没有该脚本且容器 ID 以 `_000001` 结尾时返回 `driver`，其他回退情形返回 `container-<末段 6 位>`。[源码](../../proto/yarnlog_split_proto.py#L50-L61) [回归测试](../../tests/test_yarnlog_split_proto.py#L12-L90)
- `main` 将 `directory.info` 和 `launch_container.sh` 写进角色目录的 `_meta/`，并按时间戳对 stdout/stderr 记录稳定排序后生成时间线。[源码](../../proto/yarnlog_split_proto.py#L12-L16) [源码](../../proto/yarnlog_split_proto.py#L74-L95)
