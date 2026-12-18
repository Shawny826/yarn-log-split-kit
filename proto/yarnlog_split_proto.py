"""Prototype: split a `yarn logs -applicationId` text dump into per-role/per-LogType files.

Research prototype only (not part of the repo). Byte-accurate: uses LogLength to slice
content, then asserts the trailing "End of LogType:" marker so a format drift fails loudly.

Usage: python -I yarnlog_split_proto.py <yarn.log> <out_dir>
"""
import json
import re
import sys
from pathlib import Path

HDR_CONTAINER = re.compile(rb"^Container: (\S+) on (\S+)\r?\n", re.M)
HDR_FIELD = re.compile(rb"([A-Za-z]+):\s?(.*?)\r?\n")
TS_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3}) \[([^\]]*)\] \[([^\]]*)\] \[([A-Z]+)\] - ")
META_TYPES = {"directory.info", "launch_container.sh"}


def parse_segments(data: bytes):
    pos = 0
    while True:
        m = HDR_CONTAINER.search(data, pos)
        if not m:
            return
        container, node = m.group(1).decode(), m.group(2).decode()
        p = m.end()
        fields = {}
        while True:
            line_end = data.index(b"\n", p) + 1
            line = data[p:line_end]
            p = line_end
            if line.startswith(b"====="):
                continue
            fm = HDR_FIELD.match(line)
            if not fm:
                raise ValueError(f"unexpected header line at byte {p}: {line[:80]!r}")
            fields[fm.group(1).decode()] = fm.group(2).decode()
            if fm.group(1) == b"LogContents":
                break
        length = int(fields["LogLength"])
        content = data[p:p + length]
        tail = data[p + length:p + length + 200]
        expect = b"\nEnd of LogType:" + fields["LogType"].encode()
        if not tail.startswith(expect):
            raise ValueError(f"LogLength mismatch for {container}/{fields['LogType']}: tail={tail[:60]!r}")
        yield container, node, fields["LogType"], content
        pos = p + length + len(expect)


def detect_role(container: str, launch_sh: bytes | None) -> str:
    if launch_sh is not None:
        if b"org.apache.spark.deploy.yarn.ApplicationMaster" in launch_sh:
            return "driver"
        em = re.search(rb"--executor-id (\d+)", launch_sh)
        if em:
            return f"executor-{em.group(1).decode()}"
        return f"container-{container.rsplit('_', 1)[-1][-6:]}"
    if container.endswith("_000001"):
        return "driver"
    return f"container-{container.rsplit('_', 1)[-1][-6:]}"


def timeline_records(role: str, logtype: str, text: str):
    last = None
    for raw in text.splitlines():
        m = TS_LINE.match(raw)
        if m:
            last = {"ts": m.group(1), "role": role, "logtype": logtype, "thread": m.group(2),
                    "logger": m.group(3), "level": m.group(4), "msg": raw[m.end():]}
            yield last
        elif raw.strip():
            # continuation / non-log4j line: inherit previous timestamp (or sort first if none yet)
            yield {"ts": last["ts"] if last else "", "role": role, "logtype": logtype, "thread": "",
                   "logger": "", "level": "RAW", "msg": raw}


def main(src: Path, out: Path):
    data = src.read_bytes()
    segs = list(parse_segments(data))
    launch = {c: body for c, _, t, body in segs if t == "launch_container.sh"}
    index, timeline = {}, []
    for container, node, logtype, body in segs:
        role = detect_role(container, launch.get(container))
        sub = out / role / ("_meta" if logtype in META_TYPES else "")
        sub.mkdir(parents=True, exist_ok=True)
        (sub / logtype).write_bytes(body)
        entry = index.setdefault(role, {"container": container, "node": node, "logtypes": {}})
        entry["logtypes"][logtype] = len(body)
        if logtype in ("stdout", "stderr"):
            timeline.extend(timeline_records(role, logtype, body.decode("utf-8", "replace")))
    timeline.sort(key=lambda r: r["ts"])  # stable: keeps per-file order for equal ts
    with (out / "timeline.jsonl").open("w", encoding="utf-8") as f:
        for r in timeline:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with (out / "timeline.log").open("w", encoding="utf-8") as f:
        for r in timeline:
            f.write(f"{r['ts'] or '-':23} {r['role']:<11} {r['logtype']:<6} {r['level']:<5} {r['msg']}\n")
    (out / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"segments={len(segs)} roles={sorted(index)} timeline_records={len(timeline)}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
