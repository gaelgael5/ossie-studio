"""Adresses des images de la stack d'installation (`deploy/compose.yaml`, `install.sh`).

Elles viennent des registres publics, ou d'un registre interne si une variable le dit. Les
versions, elles, restent fixées par le compose.
"""

import os
import platform
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
REGISTRIES = ("OSSIE_REGISTRY", "POSTGRES_REGISTRY", "LITELLM_REGISTRY")
SECRETS = {
    name: "x"
    for name in (
        "POSTGRES_PASSWORD",
        "OSSIE_DB_PASSWORD",
        "SESSION_SECRET",
        "SECRETS_MASTER_KEY",
        "LITELLM_MASTER_KEY",
        "LITELLM_SALT_KEY",
        "LITELLM_POSTGRES_PASSWORD",
    )
}
# Ni la configuration du poste ni un `.env` voisin n'entrent dans les tests.
ENV = {
    k: v
    for k, v in os.environ.items()
    if not k.startswith(("OSSIE_", "POSTGRES_", "LITELLM_", "COMPOSE_"))
    and k not in {"DATABASE_URL", "PUBLIC_BASE_URL"}
}


def _compose_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "compose", "version"], capture_output=True).returncode == 0


def _images(**env: str) -> set[str]:
    """Les images que Compose irait chercher, passerelle LiteLLM comprise."""
    command = ["docker", "compose", "--env-file", os.devnull, "-f", str(DEPLOY / "compose.yaml")]
    done = subprocess.run(
        [*command, "--profile", "litellm", "config", "--images"],
        env=ENV | SECRETS | {"SESSION_COOKIE_SECURE": "true"} | env,
        check=True,
        capture_output=True,
        text=True,
    )
    return set(done.stdout.split())


@pytest.mark.skipif(not _compose_available(), reason="docker compose absent")
def test_images_publiques_par_defaut_et_registre_interne() -> None:
    public = _images()
    assert {
        "postgres:16",
        "ghcr.io/gaelgael5/ossie-studio-backend:latest",
        "ghcr.io/gaelgael5/ossie-studio-frontend:latest",
    } < public
    assert _images(**dict.fromkeys(REGISTRIES, "")) == public

    internal = _images(**dict.fromkeys(REGISTRIES, "registre.example.org/ossie"))
    # Mêmes images, mêmes versions (empreinte de LiteLLM comprise), autre adresse.
    assert internal == {f"registre.example.org/ossie/{image.split('/')[-1]}" for image in public}


@pytest.fixture
def kit(tmp_path: Path) -> Path:
    """Un kit décompressé, avec un faux `docker` qui note l'adresse que Compose verrait."""
    path = tmp_path / "ossie-studio"
    path.mkdir()
    for name in ("compose.yaml", "compose.base-externe.yaml", "install.sh"):
        shutil.copy(DEPLOY / name, path / name)
    (path / "VERSION").write_text("1.2.3\n")
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "docker").write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in\n'
        '  "compose version --short") echo 2.30.0 ;;\n'
        f'  "compose pull") echo "${{OSSIE_REGISTRY-absente}}" > "{tmp_path}/vu" ;;\n'
        "esac\n"
    )
    (fake / "docker").chmod(0o755)
    (fake / "curl").write_text("#!/usr/bin/env bash\n")
    (fake / "curl").chmod(0o755)
    return path


def _install(kit: Path, **env: str) -> subprocess.CompletedProcess[str]:
    path = f"{kit.parent / 'bin'}{os.pathsep}{ENV['PATH']}"
    return subprocess.run(
        ["bash", str(kit / "install.sh")],
        env=ENV | {"PATH": path} | env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )


amd64 = pytest.mark.skipif(
    platform.system() != "Linux" or platform.machine() != "x86_64", reason="kit : Linux x86_64"
)


@amd64
def test_installateur_garde_le_registre_au_lancement_suivant(kit: Path) -> None:
    done = _install(kit, OSSIE_REGISTRY="registre.example.org/ossie/")
    assert done.returncode == 0, done.stderr
    assert "OSSIE_REGISTRY='registre.example.org/ossie'\n" in (kit / ".env").read_text()
    # Compose lit le .env : la valeur d'origine, avec son « / » final, ne passe pas devant.
    assert (kit.parent / "vu").read_text() == "absente\n"

    assert _install(kit).returncode == 0
    assert "OSSIE_REGISTRY='registre.example.org/ossie'\n" in (kit / ".env").read_text()


@amd64
def test_installateur_sans_registre_n_ecrit_rien(kit: Path) -> None:
    done = _install(kit)
    assert done.returncode == 0, done.stderr
    assert not any(name in (kit / ".env").read_text() for name in REGISTRIES)


@amd64
def test_installateur_refuse_une_adresse_en_https(kit: Path) -> None:
    done = _install(kit, POSTGRES_REGISTRY="https://registre.example.org/ossie")
    assert done.returncode == 1
    assert "sans https://" in done.stderr
