"""Contrat de messages (MOM, ticket docflow 49e90b62) : format, contrôles à la lecture,
versions figées et écritures. Fichiers seulement (`tmp_path`), aucune base.

L'exemple est inventé : une boutique en ligne qui publie ses commandes passées et ses
expéditions."""

from __future__ import annotations

from pathlib import Path

import pytest

from ossie_studio.contrats.format import (
    FORMAT_MESSAGES,
    Contract,
    ContractError,
    check_contract,
    deposit_version,
    is_frozen,
    read_contract,
    remove_version,
    save_contract,
)
from ossie_studio.contrats.messages import (
    create_messages_version,
    drop_channel,
    drop_message,
    latest_technology,
    put_channel,
    put_message,
    read_messages_spec,
    set_messages_version_note,
    set_technology,
    update_messages,
)
from ossie_studio.contrats.messages_model import (
    Channel,
    Envelope,
    Header,
    Message,
    MessagesSpec,
    Payload,
    dump_messages,
    is_valid_mqtt_topic,
    parse_messages,
    spec_problems,
)

KEY = "CTR-BOUTIQUE"
NOW = "2026-12-17T10:00:00Z"
LATER = "2026-12-17T11:00:00Z"
CONTENT = "contrats/boutique.ctr-boutique.{}.messages.yaml"

SCHEMA_JSON = '{\n  "type": "object",\n  "properties": {"numero": {"type": "string"}}\n}\n'
SCHEMA_YAML = "type: object\nproperties:\n  numero:\n    type: string\n"

_COMMANDES = Channel(
    name="commandes.passees",
    description="Les commandes payées par la boutique.",
    envelope=Envelope(
        topic="boutique.commandes",
        key="Numéro de la commande",
        headers=(Header("correlation-id", "Identifiant de suivi", required=True),),
    ),
)
_COMMANDE_PASSEE = Message(
    "CommandePassee", "Une commande vient d'être payée.", Payload(schema=SCHEMA_JSON)
)


def _contract(root: Path) -> None:
    contract = Contract(KEY, "Boutique en ligne", FORMAT_MESSAGES, domain="boutique")
    assert save_contract(root, contract, create=True) == []


def _write(root: Path, change, name: str = "v1"):  # type: ignore[no-untyped-def]
    return update_messages(root, KEY, name, change, now=LATER)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    _contract(tmp_path)
    create_messages_version(tmp_path, KEY, "v1", technology="kafka", now=NOW)
    return tmp_path


# --- Format -------------------------------------------------------------------------------


def test_le_yaml_d_une_version_se_relit_a_l_identique() -> None:
    spec = MessagesSpec(
        "kafka",
        (Channel(_COMMANDES.name, envelope=_COMMANDES.envelope, messages=(_COMMANDE_PASSEE,)),),
    )
    text = dump_messages(spec)
    assert parse_messages(text) == spec
    assert dump_messages(parse_messages(text)) == text
    assert text.startswith("technology: kafka\nchannels:\n- name: commandes.passees\n")


def test_le_schema_est_garde_tel_que_saisi() -> None:
    """Critère : rangé tel que saisi, aucune clé triée, le JSON reste du JSON."""
    unsorted = '{\n  "z": 1,\n  "type": "object",\n  "a": {}\n}\n'
    spec = MessagesSpec(
        "kafka",
        (
            Channel(
                "c",
                envelope=Envelope(topic="t"),
                messages=(Message("M", payload=Payload(schema=unsorted)),),
            ),
        ),
    )
    text = dump_messages(spec)
    assert "schema: |" in text
    assert parse_messages(text).channels[0].messages[0].payload.schema == unsorted


def test_sujets_mqtt() -> None:
    for topic in ("boutique/+/commandes", "boutique/#", "#", "+", "boutique/commandes"):
        assert is_valid_mqtt_topic(topic), topic
    for topic in ("boutique/#/commandes", "boutique+/x", "a/b#", ""):
        assert not is_valid_mqtt_topic(topic), topic


def test_problemes_signales_et_bloquants() -> None:
    def codes(spec: MessagesSpec) -> list[str]:
        return [p.code for p in spec_problems(spec, "p", 0, "v1")]

    assert codes(MessagesSpec("kafka")) == ["contract_messages_no_channel"]
    assert codes(MessagesSpec("ibm")) == [
        "contract_messages_technology_unknown",
        "contract_messages_no_channel",
    ]
    bare = Channel("c")
    assert codes(MessagesSpec("kafka", (bare,))) == [
        "contract_messages_destination_missing",
        "contract_messages_channel_no_message",
    ]
    mqtt = Channel(
        "c",
        envelope=Envelope(topic="a/#/b", qos=-1, exchange="x"),
        messages=(Message("M", payload=Payload(schema="- a\n- b\n")),),
    )
    assert codes(MessagesSpec("mqtt", (mqtt,))) == [
        "contract_messages_envelope_field_unused",
        "contract_messages_topic_invalid",
        "contract_messages_qos_invalid",
        "contract_messages_schema_not_object",
    ]


# --- Écritures et versions -----------------------------------------------------------------


def test_creer_ecrire_et_relire(root: Path) -> None:
    """Critère 1 : Kafka, deux canaux, un message par canal avec un schéma collé."""
    expeditions = Channel("expeditions", envelope=Envelope(topic="boutique.expeditions"))
    _write(root, lambda s: put_channel(s, _COMMANDES, create=True))
    _write(root, lambda s: put_channel(s, expeditions, create=True))
    _write(root, lambda s: put_message(s, _COMMANDES.name, _COMMANDE_PASSEE, create=True))
    _write(
        root,
        lambda s: put_message(
            s,
            "expeditions",
            Message("ExpeditionPartie", payload=Payload(schema=SCHEMA_YAML)),
            create=True,
        ),
    )
    contract = read_contract(root, KEY)
    assert contract is not None
    spec = read_messages_spec(root, contract, "v1")
    assert spec.technology == "kafka"
    assert [c.name for c in spec.channels] == ["commandes.passees", "expeditions"]
    assert spec.channels[0].messages[0].payload.schema == SCHEMA_JSON
    assert spec.channels[1].messages[0].payload.schema == SCHEMA_YAML
    assert check_contract(root, contract) == []
    assert contract.versions[0].updated_at == LATER
    assert latest_technology(root, contract) == "kafka"
    assert (root / CONTENT.format("v1")).is_file()


@pytest.mark.parametrize(
    ("schema", "code"),
    [
        ("type: object\n  properties: [", "contract_messages_schema_unreadable"),
        ('{"type": "object",', "contract_messages_schema_unreadable"),
        ("- numero\n- montant\n", "contract_messages_schema_not_object"),
        ('["numero"]', "contract_messages_schema_not_object"),
    ],
)
def test_un_schema_illisible_est_refuse_et_rien_n_est_ecrit(
    root: Path, schema: str, code: str
) -> None:
    """Critère 3 : YAML cassé, ou une liste au lieu d'un objet ; rien n'est écrit."""
    _write(root, lambda s: put_channel(s, _COMMANDES, create=True))
    before = (root / CONTENT.format("v1")).read_bytes()
    bad = Message("CommandePassee", payload=Payload(schema=schema))
    with pytest.raises(ContractError) as refused:
        _write(root, lambda s: put_message(s, _COMMANDES.name, bad, create=True))
    assert refused.value.code == code
    assert "CommandePassee" in refused.value.detail
    assert (root / CONTENT.format("v1")).read_bytes() == before


def test_televerser_un_yaml_ou_un_json_donne_le_meme_resultat_qu_un_collage(root: Path) -> None:
    """Critère 4 : le texte d'un fichier téléversé passe par le même chemin qu'un collage ;
    le YAML et le JSON du même schéma se lisent au même objet."""
    from ossie_studio.contrats.messages_model import read_schema

    assert read_schema(SCHEMA_JSON) == read_schema(SCHEMA_YAML)
    # Un JSON indenté par des tabulations n'est pas du YAML : il se lit quand même.
    assert read_schema('{\n\t"type": "object"\n}') == {"type": "object"}


def test_un_contrat_sans_canal_s_enregistre_mais_est_signale(root: Path) -> None:
    contract = read_contract(root, KEY)
    assert contract is not None
    assert [p.code for p in check_contract(root, contract)] == ["contract_messages_no_channel"]
    # Le manifeste reste modifiable (tags, description…) : le signalement ne bloque rien.
    assert save_contract(root, contract, create=False) == []


def test_seules_les_anciennes_versions_sont_figees(root: Path) -> None:
    """Critère 5 : écriture sur une ancienne version refusée ; la nouvelle est une copie."""
    _write(root, lambda s: put_channel(s, _COMMANDES, create=True))
    _write(root, lambda s: put_message(s, _COMMANDES.name, _COMMANDE_PASSEE, create=True))
    create_messages_version(root, KEY, "v2", now=LATER)
    contract = read_contract(root, KEY)
    assert contract is not None
    assert is_frozen(contract, "v1") and not is_frozen(contract, "v2")
    assert read_messages_spec(root, contract, "v2") == read_messages_spec(root, contract, "v1")
    for write in (
        lambda: _write(root, lambda s: drop_channel(s, _COMMANDES.name)),
        lambda: set_messages_version_note(root, KEY, "v1", "Note", now=LATER),
        lambda: remove_version(root, KEY, "v1"),
    ):
        with pytest.raises(ContractError) as refused:
            write()
        assert refused.value.code == "contract_version_frozen"
    # La dernière reste modifiable.
    _write(root, lambda s: drop_message(s, _COMMANDES.name, "CommandePassee"), name="v2")
    set_messages_version_note(root, KEY, "v2", "Sans message", now=LATER)
    # Retirer la dernière rouvre l'avant-dernière.
    remove_version(root, KEY, "v2")
    assert not (root / CONTENT.format("v2")).exists()
    reopened = read_contract(root, KEY)
    assert reopened is not None and not is_frozen(reopened, "v1")


def test_changer_de_technologie_retire_les_champs_qui_ne_s_appliquent_plus(root: Path) -> None:
    _write(root, lambda s: put_channel(s, _COMMANDES, create=True))
    _write(root, lambda s: set_technology(s, "rabbitmq"))
    contract = read_contract(root, KEY)
    assert contract is not None
    envelope = read_messages_spec(root, contract, "v1").channels[0].envelope
    # Le topic et la clé sont propres à Kafka ; les en-têtes existent aussi en RabbitMQ.
    assert envelope == Envelope(headers=_COMMANDES.envelope.headers)
    with pytest.raises(ContractError) as refused:
        _write(root, lambda s: set_technology(s, "ibm"))
    assert refused.value.code == "contract_messages_technology_unknown"


def test_une_enveloppe_ne_garde_que_les_champs_de_la_technologie(root: Path) -> None:
    mixed = Channel("c", envelope=Envelope(topic="t", qos=1, exchange="x", retain=True))
    _write(root, lambda s: put_channel(s, mixed, create=True))
    contract = read_contract(root, KEY)
    assert contract is not None
    assert read_messages_spec(root, contract, "v1").channels[0].envelope == Envelope(topic="t")


def test_noms_uniques_et_renommage(root: Path) -> None:
    _write(root, lambda s: put_channel(s, _COMMANDES, create=True))
    _write(root, lambda s: put_message(s, _COMMANDES.name, _COMMANDE_PASSEE, create=True))
    with pytest.raises(ContractError) as refused:
        _write(root, lambda s: put_channel(s, _COMMANDES, create=True))
    assert refused.value.code == "contract_messages_duplicate"
    renamed = Channel("commandes", envelope=Envelope(topic="boutique.commandes"))
    _write(root, lambda s: put_channel(s, renamed, previous=_COMMANDES.name))
    contract = read_contract(root, KEY)
    assert contract is not None
    channel = read_messages_spec(root, contract, "v1").channels[0]
    # L'écran d'un canal n'écrit pas ses messages : ils sont gardés.
    assert (channel.name, [m.name for m in channel.messages]) == ("commandes", ["CommandePassee"])
    with pytest.raises(ContractError) as missing:
        _write(root, lambda s: drop_message(s, "commandes", "Inconnu"))
    assert missing.value.code == "contract_messages_item_not_found"


def test_la_premiere_version_demande_sa_technologie(tmp_path: Path) -> None:
    _contract(tmp_path)
    with pytest.raises(ContractError) as refused:
        create_messages_version(tmp_path, KEY, "v1", now=NOW)
    assert refused.value.code == "contract_messages_technology_unknown"


def test_rien_ne_se_depose_dans_un_contrat_de_messages(root: Path) -> None:
    with pytest.raises(ContractError) as refused:
        deposit_version(root, KEY, "v9", "contrat.yaml", b"openapi: 3.0.0\n")
    assert refused.value.code == "contract_version_not_depositable"


def test_les_ecritures_de_messages_refusent_un_contrat_de_fichiers(tmp_path: Path) -> None:
    contract = Contract("CTR-FICHIERS", "Fichiers", "fichiers", domain="boutique")
    assert save_contract(tmp_path, contract, create=True) == []
    with pytest.raises(ContractError) as refused:
        create_messages_version(tmp_path, "CTR-FICHIERS", "v1", technology="kafka", now=NOW)
    assert refused.value.code == "contract_messages_format_required"
