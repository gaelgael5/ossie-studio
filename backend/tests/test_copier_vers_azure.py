"""`scripts/copier-vers-azure.sh` : copie de `main` vers un dépôt Azure Repos.

Deux dépôts nus locaux tiennent la place de GitHub (`origin`) et d'Azure (`azure`).
"""

import base64
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "copier-vers-azure.sh"
PIPELINE = ROOT / ".azure-pipelines" / "copier-depuis-github.yml"
IMAGES_PIPELINE = ROOT / ".azure-pipelines" / "construire-images.yml"

# Ni la configuration git du poste ni celle de la CI n'entrent dans les tests.
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "AZURE_"))} | {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "Ada",
    "GIT_AUTHOR_EMAIL": "ada@example.com",
    "GIT_COMMITTER_NAME": "Ada",
    "GIT_COMMITTER_EMAIL": "ada@example.com",
    "no_proxy": "127.0.0.1",
}


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _commit(clone: Path, name: str, text: str) -> str:
    """Un fichier de plus, livré sur la branche `main` du dépôt distant du clone."""
    (clone / name).write_text(text)
    _git(clone, "add", name)
    _git(clone, "commit", "-m", f"Ajoute {name}")
    _git(clone, "push", "origin", "HEAD:main")
    return _git(clone, "rev-parse", "HEAD")


def _run(clone: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    script = clone / "scripts" / SCRIPT.name
    return subprocess.run(
        ["bash", str(script), *args], env=ENV | env, capture_output=True, text=True
    )


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """Un clone de « GitHub » qui contient le script, avec un dépôt « Azure » vide déclaré."""
    for name in ("github.git", "azure.git"):
        _git(tmp_path, "init", "--bare", "--initial-branch=main", name)
    _git(tmp_path, "clone", "github.git", "clone")
    path = tmp_path / "clone"
    (path / "scripts").mkdir()
    shutil.copy(SCRIPT, path / "scripts" / SCRIPT.name)
    _git(path, "add", "scripts")
    _commit(path, "un.txt", "un")
    _git(path, "remote", "add", "azure", str(tmp_path / "azure.git"))
    return path


def _azure(clone: Path) -> Path:
    return clone.parent / "azure.git"


def test_premiere_copie_memes_fichiers_sans_l_historique(clone: Path) -> None:
    source = _commit(clone, "deux.txt", "deux")
    done = _run(clone)
    assert done.returncode == 0, done.stderr
    azure = _azure(clone)
    assert _git(azure, "rev-parse", "main^{tree}") == _git(clone, "rev-parse", f"{source}^{{tree}}")
    assert _git(azure, "rev-list", "--count", "main") == "1"
    assert f"Source-Commit: {source}" in _git(azure, "log", "-1", "--format=%B", "main")


def test_copies_suivantes_un_commit_chacune_et_rien_si_a_jour(clone: Path) -> None:
    assert _run(clone).returncode == 0
    _commit(clone, "deux.txt", "deux")
    _commit(clone, "trois.txt", "trois")
    assert _run(clone).returncode == 0
    head = _git(_azure(clone), "rev-parse", "main")
    assert _git(_azure(clone), "rev-list", "--count", "main") == "2"
    again = _run(clone)
    assert again.returncode == 0
    assert "Déjà à jour" in again.stdout
    assert _git(_azure(clone), "rev-parse", "main") == head


def test_copie_github_et_pas_le_poste(clone: Path) -> None:
    source = _git(clone, "rev-parse", "HEAD")
    (clone / "local.txt").write_text("pas poussé")
    _git(clone, "add", "local.txt")
    _git(clone, "commit", "-m", "Pas poussé")
    (clone / "un.txt").write_text("en cours")
    assert _run(clone).returncode == 0
    assert _git(_azure(clone), "rev-parse", "main^{tree}") == _git(
        clone, "rev-parse", f"{source}^{{tree}}"
    )


def test_commit_fait_sur_azure_arrete_puis_remplacer(clone: Path) -> None:
    assert _run(clone).returncode == 0
    other = clone.parent / "autre"
    _git(clone.parent, "clone", "azure.git", "autre")
    foreign = _commit(other, "azure.txt", "fait sur Azure")
    source = _commit(clone, "deux.txt", "deux")

    refused = _run(clone)
    assert refused.returncode == 1
    assert "Ajoute azure.txt" in refused.stderr
    assert _git(_azure(clone), "rev-parse", "main") == foreign

    assert _run(clone, "--remplacer").returncode == 0
    azure = _azure(clone)
    assert _git(azure, "rev-parse", "main^{tree}") == _git(clone, "rev-parse", f"{source}^{{tree}}")
    # Le commit fait sur Azure n'est pas perdu : il reste dans l'historique.
    assert _git(azure, "rev-parse", "main~1") == foreign


def test_sans_depot_azure_declare_le_dit(clone: Path) -> None:
    _git(clone, "remote", "remove", "azure")
    done = _run(clone)
    assert done.returncode == 1
    assert "git remote add azure" in done.stderr


def test_jeton_envoye_a_azure_et_jamais_affiche(clone: Path) -> None:
    seen: list[str | None] = []

    class Refuse(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers.get("Authorization"))
            self.send_error(403)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        _git(clone, "remote", "set-url", "azure", f"http://127.0.0.1:{server.server_port}/depot")
        done = _run(clone, AZURE_DEVOPS_EXT_PAT="jeton-invente")
    finally:
        server.shutdown()
        server.server_close()
    basic = base64.b64encode(b":jeton-invente").decode()
    assert seen and set(seen) == {f"Basic {basic}"}
    assert done.returncode == 1
    assert "refuse la connexion" in done.stderr
    assert "jeton-invente" not in done.stdout + done.stderr
    assert basic not in done.stdout + done.stderr


def _pipeline(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _run_step(
    clone: Path, pipeline: Path, workdir: str, **given: str
) -> subprocess.CompletedProcess[str]:
    """L'étape `bash` d'un pipeline, dans un dossier préparé comme le fait l'agent d'Azure.

    L'agent nomme `origin` le dépôt Azure, n'en lit qu'un commit et se pose dessus sans
    branche locale.
    """
    (job,) = _pipeline(pipeline)["jobs"]
    (step,) = [s for s in job["steps"] if "bash" in s]
    work = clone.parent / workdir
    head = _git(_azure(clone), "rev-parse", "main")
    _git(clone.parent, "init", workdir)
    _git(work, "remote", "add", "origin", _azure(clone).as_uri())
    _git(work, "fetch", "--depth=1", "origin", f"+{head}:refs/remotes/origin/{head}")
    _git(work, "checkout", "--force", f"refs/remotes/origin/{head}")
    assert given.keys() <= step.get("env", {}).keys()
    return subprocess.run(
        ["bash", "-c", step["bash"]], cwd=work, env=ENV | given, capture_output=True, text=True
    )


def _run_pipeline(clone: Path, workdir: str, remplacer: str) -> subprocess.CompletedProcess[str]:
    github = str(clone.parent / "github.git")
    return _run_step(clone, PIPELINE, workdir, GITHUB_URL=github, REMPLACER=remplacer)


def test_pipeline_azure_copie_github(clone: Path) -> None:
    assert _run(clone).returncode == 0
    source = _commit(clone, "deux.txt", "deux")
    done = _run_pipeline(clone, "agent", "False")
    assert done.returncode == 0, done.stderr
    azure = _azure(clone)
    assert _git(azure, "rev-parse", "main^{tree}") == _git(clone, "rev-parse", f"{source}^{{tree}}")
    assert _git(azure, "rev-list", "--count", "main") == "2"


def test_pipeline_azure_ne_remplace_que_si_on_le_coche(clone: Path) -> None:
    assert _run(clone).returncode == 0
    _git(clone.parent, "clone", "azure.git", "autre")
    foreign = _commit(clone.parent / "autre", "azure.txt", "fait sur Azure")
    assert _run_pipeline(clone, "agent1", "False").returncode == 1
    assert _git(_azure(clone), "rev-parse", "main") == foreign
    assert _run_pipeline(clone, "agent2", "True").returncode == 0
    assert _git(_azure(clone), "rev-parse", "main~1") == foreign


def test_pipeline_azure_ne_se_relance_pas_tout_seul() -> None:
    assert _pipeline(PIPELINE)["trigger"] == "none"


def test_pipeline_des_images_prend_la_version_de_github(clone: Path) -> None:
    source = _commit(clone, "deux.txt", "deux")
    assert _run(clone).returncode == 0
    done = _run_step(clone, IMAGES_PIPELINE, "agent")
    assert done.returncode == 0, done.stderr
    assert f"variable=sourceCommit]{source}\n" in done.stdout
    assert f"variable=imageVersion]sha-{source[:7]}\n" in done.stdout


def test_pipeline_des_images_refuse_un_commit_fait_sur_azure(clone: Path) -> None:
    assert _run(clone).returncode == 0
    _git(clone.parent, "clone", "azure.git", "autre")
    _commit(clone.parent / "autre", "azure.txt", "fait sur Azure")
    done = _run_step(clone, IMAGES_PIPELINE, "agent")
    assert done.returncode == 1
    assert "setvariable" not in done.stdout


def test_pipeline_des_images_construit_celles_de_la_stack() -> None:
    """Les images envoyées portent les noms que la stack d'installation va chercher."""
    (job,) = _pipeline(IMAGES_PIPELINE)["jobs"]
    components = [entry["composant"] for entry in job["strategy"]["matrix"].values()]
    tasks = {s["inputs"]["command"]: s["inputs"] for s in job["steps"] if "task" in s}
    # `buildAndPush` ignorerait les arguments de construction (page « À propos »).
    assert tasks.keys() == {"build", "push"}
    for key in ("containerRegistry", "repository", "tags"):
        assert tasks["build"][key] == tasks["push"][key]
    compose = (ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    for component in components:
        name = tasks["build"]["repository"].replace("$(composant)", component)
        assert f"/{name.removeprefix('ossie/')}:" in compose
        assert (ROOT / component / "Dockerfile").is_file()
    assert len(components) == compose.count("${OSSIE_REGISTRY:-")
