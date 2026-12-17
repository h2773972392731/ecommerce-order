import argparse
import fcntl
import os
import subprocess

from deploy import PRIVATE, PROJECT, read_secret
from prepare_test_dbs import TEST_DATABASES


def main():
    parser = argparse.ArgumentParser(description="运行远端独立 MySQL 集成测试")
    parser.add_argument(
        "suite", choices=["all", *TEST_DATABASES], default="all", nargs="?"
    )
    choice = parser.parse_args().suite
    suites = TEST_DATABASES if choice == "all" else [choice]
    for suite in suites:
        name = f"{suite}_test_db_password"
        if not (PRIVATE / name).is_file():
            raise SystemExit(
                "请先运行 scripts/prepare_test_dbs.py 初始化测试库"
            )
        target = PROJECT / suite / "compose.test.yml"
        environment = {
            **os.environ, "ORDER_TEST_DB_PASSWORD": read_secret(name)
        }
        with (PRIVATE / f"{suite}_tests.lock").open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            subprocess.run(
                [
                    "docker", "compose", "-f", str(target), "run", "--rm",
                    "--build", "-T", "test",
                ],
                env=environment,
                check=True,
            )


if __name__ == "__main__":
    main()
