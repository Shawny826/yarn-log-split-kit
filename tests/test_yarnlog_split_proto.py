import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from proto.yarnlog_split_proto import detect_role, main


class DetectRoleFallbackTests(unittest.TestCase):
    def test_missing_launch_script_identifies_driver_by_container_suffix(self):
        container = "container_1777344560371_0024_01_000001"

        self.assertEqual(detect_role(container, None), "driver")

    def test_missing_launch_script_uses_container_role_for_other_suffixes(self):
        cases = (
            ("container_1777344560371_0024_01_000002", "container-000002"),
            ("container_1777344560371_0024_01_000003", "container-000003"),
        )

        for container, expected in cases:
            with self.subTest(container=container):
                self.assertEqual(detect_role(container, None), expected)

    def test_present_unrecognized_launch_script_does_not_use_driver_suffix_rule(self):
        container = "container_1777344560371_0024_01_000001"

        self.assertEqual(detect_role(container, b"unrecognized launch script"), "container-000001")

    def test_recognized_launch_script_takes_precedence_over_container_suffix(self):
        container = "container_1777344560371_0024_01_000002"

        self.assertEqual(
            detect_role(container, b"org.apache.spark.deploy.yarn.ApplicationMaster"),
            "driver",
        )
        self.assertEqual(detect_role(container, b"--executor-id 7"), "executor-7")


class SplitFallbackIntegrationTests(unittest.TestCase):
    def test_missing_launch_segments_create_brief_role_names(self):
        containers = (
            "container_1777344560371_0024_01_000001",
            "container_1777344560371_0024_01_000002",
            "container_1777344560371_0024_01_000003",
        )
        source = b"".join(self._stdout_segment(container) for container in containers)

        Path("out").mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir="out") as temp_dir:
            temp_path = Path(temp_dir)
            source_path = temp_path / "yarn.log"
            output_path = temp_path / "split"
            source_path.write_bytes(source)

            with contextlib.redirect_stdout(io.StringIO()):
                main(source_path, output_path)

            index = json.loads((output_path / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(set(index), {"driver", "container-000002", "container-000003"})
            for role in index:
                with self.subTest(role=role):
                    self.assertTrue((output_path / role / "stdout").is_file())

    @staticmethod
    def _stdout_segment(container):
        container_line = f"Container: {container} on node-1_123\n".encode("ascii")
        body = b"synthetic log line\n"
        end_marker = b"End of LogType:stdout"
        return b"".join(
            (
                container_line,
                b"LogAggregationType: AGGREGATED\n",
                b"=" * (len(container_line) - 1) + b"\n",
                b"LogType:stdout\n",
                b"LogLastModifiedTime:0\n",
                f"LogLength:{len(body)}\n".encode("ascii"),
                b"LogContents:\n",
                body,
                b"\n",
                end_marker,
                b"\n",
                b"*" * (len(end_marker) + 50),
                b"\n\n",
            )
        )


if __name__ == "__main__":
    unittest.main()
