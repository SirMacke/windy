"""Run install.sh in a copy of the project with a temporary HOME.

Every command that could touch the machine (sudo, systemctl, loginctl) or the network (pip)
is replaced by a stub that only logs its arguments.
"""
import getpass
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TELEMETRY = Path(__file__).parents[1]
USER = getpass.getuser()

LOG = 'echo "$(basename "$0") $*" >> "$STUB_LOG"\n'
STUBS = {
    "sleep": "",
    "loginctl": LOG + '[ "$FAIL" != linger ]\n',
    # ENABLED lists the services of an earlier install, such as "user:windy-api.service"
    "systemctl": 'if [[ " $* " == *" is-enabled "* ]]; then\n'
    '    mode=system; [ "$1" != --user ] || mode=user\n'
    '    [[ " $ENABLED " == *" $mode:${!#} "* ]]; exit\n'
    "fi\n" + LOG + 'case " $* " in *" $FAIL "*) exit 1 ;; esac\n',
    # "sudo tee <file>" is how a system unit is written: keep its input, run nothing
    "sudo": LOG + 'if [ "$1" = tee ]; then cat > "$STUB_LOG.unit"; exit; fi\n'
    'case " $* " in *" $FAIL "*) exit 1 ;; esac\n',
    # "python3 -m venv [--clear] .venv" makes a python whose pip does nothing
    "python3": LOG + '[ "$FAIL" != venv ] || { mkdir -p .venv; exit 1; }\n'
    'mkdir -p .venv/bin && cp "$STUB_VENV_PYTHON" .venv/bin/python\n',
}
VENV_PYTHON = f"""#!/bin/bash
if [ "$1 $2" = "-m pip" ]; then
    echo "pip $3" >> "$STUB_LOG"
    [ "$FAIL" != pip ] || [ "$3" != install ]
else
    exec "{sys.executable}" "$@"
fi
"""


class Project:
    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        # Not ~/windy, and with a space: the units must follow the real folder
        self.dir = self.home / "my projects" / "windy" / "telemetry"
        self.dir.mkdir(parents=True)
        for name in ("install.sh", "requirements.txt", ".env.example", "index.py"):
            shutil.copy(TELEMETRY / name, self.dir)
        shutil.copytree(TELEMETRY / "systemd", self.dir / "systemd")
        self.log_file = tmp_path / "log"
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for name, body in STUBS.items():
            self.stub(name, body)
        self.venv_python = tmp_path / "venv-python"
        self.venv_python.write_text(VENV_PYTHON)
        self.venv_python.chmod(0o755)

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def install(self, *args, fail="", cwd=None, enabled=""):
        self.log_file.write_text("")
        return subprocess.run(
            ["bash", str(self.dir / "install.sh"), *args],
            cwd=cwd or self.dir,
            env={
                "HOME": str(self.home),
                "PATH": f"{self.bin}:/usr/bin:/bin",
                "FAIL": fail,
                "ENABLED": enabled,
                "STUB_LOG": str(self.log_file),
                "STUB_VENV_PYTHON": str(self.venv_python),
            },
            capture_output=True,
            text=True,
            timeout=30,
        )

    @property
    def log(self):
        return self.log_file.read_text().splitlines()

    def user_unit(self, name):
        return self.home / ".config/systemd/user" / name


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


def verify(unit, tmp_path, *mode):
    """systemd's own check, which includes that the ExecStart program exists."""
    if not shutil.which("systemd-analyze"):
        pytest.skip("systemd-analyze is not installed")
    result = subprocess.run(
        ["systemd-analyze", *mode, "verify", "--recursive-errors=no", str(unit)],
        env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert unit.name not in result.stderr


@pytest.mark.parametrize(
    "option, name, command",
    [
        ("--all", "windy-telemetry.service", "index.py"),
        ("--collector", "windy-collector.service", "index.py --collector-only"),
        ("--api", "windy-api.service", "index.py --api-only"),
    ],
)
def test_user_install(project, tmp_path, option, name, command):
    result = project.install(option, cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    unit = project.user_unit(name)
    lines = unit.read_text().splitlines()
    assert f'ExecStart="{project.dir}/.venv/bin/python" {command}' in lines
    assert f"WorkingDirectory={project.dir}" in lines
    assert "WantedBy=default.target" in lines
    assert not [line for line in lines if line.startswith("User=") or "@" in line]
    verify(unit, tmp_path, "--user")

    assert f"systemctl --user enable {name}" in project.log
    assert f"systemctl --user restart {name}" in project.log
    assert f"loginctl enable-linger {USER}" in project.log
    # The commands it suggests are for the service it installed
    assert f"systemctl --user status {name}" in result.stdout
    assert f"journalctl --user -u {name} -f" in result.stdout


def test_system_install(project, tmp_path):
    result = project.install("--system")

    assert result.returncode == 0, result.stderr
    name = "windy-telemetry.service"
    assert f"sudo tee /etc/systemd/system/{name}" in project.log
    unit = tmp_path / name
    unit.write_text(Path(f"{project.log_file}.unit").read_text())
    lines = unit.read_text().splitlines()
    assert f'ExecStart="{project.dir}/.venv/bin/python" index.py' in lines
    assert f"User={USER}" in lines
    assert "WantedBy=multi-user.target" in lines
    verify(unit, tmp_path, "--system")
    assert not project.user_unit(name).exists()


@pytest.mark.parametrize(
    "args, off, kept",
    [
        (["--all"], ["user:windy-collector", "user:windy-api", "system:windy-telemetry"], []),
        (["--collector"], ["user:windy-telemetry", "system:windy-collector"], ["user:windy-api"]),
        (["--api"], ["user:windy-telemetry", "system:windy-api"], ["user:windy-collector"]),
        (["--system"], ["user:windy-telemetry", "system:windy-api"], ["system:windy-telemetry"]),
    ],
)
def test_turns_off_earlier_services_that_do_the_same_work(project, args, off, kept):
    enabled = " ".join(f"{service}.service" for service in off + kept)
    result = project.install(*args, enabled=enabled)

    assert result.returncode == 0, result.stderr
    command = {"user": "systemctl --user", "system": "sudo systemctl"}
    expected = {f"{command[mode]} disable --now {name}.service"
                for mode, name in (service.split(":") for service in off)}
    assert {line for line in project.log if " disable " in line} == expected


@pytest.mark.parametrize(
    "args, fail",
    [
        ([], "venv"),
        ([], "pip"),
        ([], "daemon-reload"),
        ([], "enable"),
        ([], "restart"),
        ([], "is-active"),  # started, then crashed
        ([], "linger"),
        (["--system"], "enable"),
        (["--system"], "is-active"),
    ],
)
def test_a_failing_step_fails_the_install(project, args, fail):
    result = project.install(*args, fail=fail)

    assert result.returncode != 0
    assert "Installation complete" not in result.stdout
    assert "failed" in result.stderr.lower()


@pytest.mark.parametrize("fail", ["venv", "pip"])
def test_rerun_repairs_a_half_made_environment(project, fail):
    project.install(fail=fail)
    result = project.install()

    assert result.returncode == 0, result.stderr
    assert "pip install" in project.log


def test_env_file_gets_its_own_key_and_is_kept(project):
    project.install()
    env = (project.dir / ".env").read_text()
    assert "your_secret_api_key_here" not in env

    project.install()
    assert (project.dir / ".env").read_text() == env


def test_refuses_to_run_as_root(project):
    project.stub("id", '[ "$1" = -u ] && echo 0 || echo root\n')
    result = project.install()

    assert result.returncode != 0
    assert "root" in result.stderr
    assert project.log == []


@pytest.mark.parametrize("name", ["100%", "pi's"])
def test_refuses_a_folder_systemd_would_misread(project, name):
    moved = project.home / name
    project.dir.rename(moved)
    project.dir = moved
    result = project.install()

    assert result.returncode != 0
    assert name in result.stderr
    assert project.log == []
