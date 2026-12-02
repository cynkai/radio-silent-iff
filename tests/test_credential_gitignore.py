import os
import subprocess
from pathlib import Path
from shutil import copyfile


def test_git_add_excludes_local_credentials_and_editor_copies(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path), GIT_CONFIG_NOSYSTEM="1")

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", *args], cwd=tmp_path, env=env, text=True, timeout=15,
        )

    git("init", "--quiet", "--template=")
    copyfile(Path(__file__).resolve().parents[1] / ".gitignore", tmp_path / ".gitignore")
    credentials = (
        ".env",
        ".env.local",
        "..env.local.swp",
        "#.env#",
        "#.env.local#",
        "nested/#.env.test#",
        ".streamlit/secrets.toml",
        ".streamlit/secrets.toml.bak",
        ".streamlit/.secrets.toml.swp",
        ".streamlit/#secrets.toml#",
        ".streamlit/secrets.toml.~1~",
        ".streamlit/secrets.toml.~12~",
    )
    public_files = (
        "#.environment#",
        ".streamlit/config.toml",
        ".streamlit/#config.toml#",
        ".streamlit/config.toml.~12~",
    )
    for name in (*credentials, *public_files):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.touch()

    git("add", "--all")

    assert set(git("ls-files", "--cached").splitlines()) == {".gitignore", *public_files}
