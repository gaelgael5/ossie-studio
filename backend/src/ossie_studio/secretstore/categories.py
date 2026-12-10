from __future__ import annotations

# Registre applicatif des catégories de secrets : extensible sans migration
# de la table — on ajoute une entrée ici, le schéma ne bouge pas.
SECRET_CATEGORIES: dict[str, str] = {
    "github": "GitHub",
    "gitlab": "GitLab",
    "azure_devops": "Azure DevOps",
    "oidc": "OIDC",
    "postgres": "PostgreSQL",
    "sqlserver": "SQL Server",
    "snowflake": "Snowflake",
    # Le serveur de mail de l'epic Inscription (ticket 5d38be0c).
    "listmonk": "Listmonk",
    # Le secret de l'application OAuth GitHub du compagnon Copilot (ticket b4ebfb45).
    "github_oauth": "Application OAuth GitHub",
    # Le jeton de flux (feed token) d'un utilisateur GitLab : la surveillance des
    # branches lit avec lui le flux Atom des commits d'une branche (ticket ccb505f1).
    "gitlab_feed": "Jeton de flux GitLab",
    # Les secrets des imports « API REST » (ticket cca4fc61) : un jeton envoyé en
    # `Authorization: Bearer`, un identifiant et un mot de passe en `Authorization:
    # Basic`. Seules ces catégories, et les deux qui suivent, partent vers une adresse
    # choisie dans un import (`imports/rest.py`, `SECRET_AUTH`).
    "api_token": "Jeton d'API (Bearer)",
    "api_basic": "Identifiant et mot de passe d'API (Basic)",
    # Ticket 9f2bbf44 : une clé d'API (la valeur seule ; le nom de l'en-tête ou du
    # paramètre et l'emplacement vont dans la déclaration de l'import), et l'identifiant
    # et le secret d'un client OAuth2 (flux client credentials ; l'adresse du jeton, la
    # portée et l'audience vont dans la déclaration).
    "api_key": "Clé d'API (en-tête ou paramètre)",
    "api_oauth2_client": "Client OAuth2 (client credentials)",
}

# Catégories qu'une personne peut posséder (« Mes secrets », ticket 8b109524) : celles
# des usages faits **au nom d'une personne**, les seuls à accepter son propre secret
# (`secretstore/access.py`). Aujourd'hui les imports par API (`imports/rest.py`,
# `SECRET_AUTH`). Les autres catégories ne servent qu'aux objets réglés en administration
# (connexions, OIDC, serveur de mail…), qui n'acceptent qu'un secret sans propriétaire :
# un secret personnel de ces catégories ne servirait à rien. Un ticket qui ajoute un usage
# fait au nom d'une personne (lot 2 des compagnons) ajoute sa catégorie ici.
PERSONAL_CATEGORIES: tuple[str, ...] = ("api_token", "api_basic", "api_key", "api_oauth2_client")

# MCP supplémentaires des compagnons (ticket e1c4c9ae). `mcp_token` : le jeton d'accès à
# un serveur MCP, envoyé en `Authorization: Bearer` au seul MCP où il est branché ; une
# personne peut le posséder (son accès personnel), l'administrateur peut en partager un.
# `mcp_oauth` : la connexion OAuth que le serveur obtient pour une personne — créée par
# le serveur à son nom, jamais saisie (elle n'est donc pas dans `PERSONAL_CATEGORIES`).
# `mcp_oauth_client` : le secret de l'application OAuth enregistrée chez l'éditeur d'un
# MCP, réglé par l'administrateur. Aucune ne part vers l'adresse d'un import.
SECRET_CATEGORIES["mcp_token"] = "Jeton d'un serveur MCP (Bearer)"  # noqa: S105 — un libellé
SECRET_CATEGORIES["mcp_oauth"] = "Connexion OAuth à un serveur MCP"
SECRET_CATEGORIES["mcp_oauth_client"] = "Application OAuth d'un serveur MCP"
PERSONAL_CATEGORIES += ("mcp_token",)
# Accès global d'un MCP supplémentaire (ticket 21ea221f) : le jeton saisi par
# l'administrateur, rangé par le serveur sans propriétaire. Catégorie à part pour que
# personne ne puisse le choisir comme accès individuel, même partagé par erreur.
SECRET_CATEGORIES["mcp_global_token"] = "Jeton de l'accès global à un serveur MCP"  # noqa: S105

# Connexions Salesforce (ticket 8f6ce237). `salesforce` : le secret client de
# l'External Client App, saisi par l'administrateur et désigné par une connexion.
# `salesforce-token` : le jeton de rafraîchissement d'une connexion utilisateur — rangé
# par le serveur au retour de Salesforce, jamais saisi, et supprimé avec la connexion.
SECRET_CATEGORIES["salesforce"] = "Salesforce (secret client)"
SECRET_CATEGORIES["salesforce-token"] = "Salesforce (jeton de connexion utilisateur)"

# Connexions par personne (Gael, 08/12/2026) : une connexion à une forge, à une base ou à
# une org Salesforce appartient à qui la crée ; son secret peut donc être le sien.
PERSONAL_CATEGORIES += (
    "github",
    "gitlab",
    "azure_devops",
    "postgres",
    "sqlserver",
    "snowflake",
    "salesforce",
)

# Connexions de modèles des compagnons (ticket 4c851115) : la clé commune d'une
# connexion, saisie par l'administrateur sur l'écran des connexions, rangée par le
# serveur comme secret sans propriétaire et non partagé, supprimée avec la connexion.
SECRET_CATEGORIES["companion_connection_key"] = "Clé commune d'une connexion de modèles"

# Clé personnelle d'une personne sur une connexion de modèles (ticket cbcd24b2) : un
# secret dont la personne est propriétaire, rangé par le serveur depuis la page de
# personnalisation du compagnon, la seule où il se gère (décision 1 du ticket). Hors de
# `PERSONAL_CATEGORIES` : « Mes secrets » n'en crée pas.
SECRET_CATEGORIES["companion_personal_key"] = "Clé personnelle d'une connexion de modèles"

# Catégories gérées sur une autre page que « Mes secrets », et jamais proposées au choix
# pour un autre usage : les listes de secrets (`api/secrets.py`) les écartent. Ticket
# cbcd24b2, point d'arrêt de sa latitude : une clé personnelle de modèle montrée dans
# « Mes secrets » ou dans les sélecteurs (imports par API…) laisserait croire qu'elle
# sert ailleurs, ou qu'on la gère là ; elle ne sert qu'à sa connexion.
UNLISTED_CATEGORIES: tuple[str, ...] = ("companion_personal_key",)

USER_TOKEN = "user_token"  # noqa: S105 — nom d'une forme de saisie, pas un secret

# Forme de saisie de la valeur, par catégorie. « masked » : un champ texte
# masqué (jeton, mot de passe, client secret…). « keyfile » : un fichier de clé
# privée et une phrase de passe facultative (Snowflake), ouverte à la création —
# c'est la clé ouverte qui est stockée, la phrase de passe n'est pas conservée.
SECRET_CATEGORY_INPUTS: dict[str, str] = {slug: "masked" for slug in SECRET_CATEGORIES}
SECRET_CATEGORY_INPUTS["snowflake"] = "keyfile"
# « user_token » : un utilisateur d'API (en clair à la saisie) et un jeton (masqué),
# rangés ensemble sous la forme `utilisateur:jeton`, celle de l'en-tête
# `Authorization: token utilisateur:jeton` de Listmonk (ticket 5d38be0c) — le code
# d'envoi la relit telle quelle.
SECRET_CATEGORY_INPUTS["listmonk"] = USER_TOKEN
# Même forme pour l'authentification Basic d'une API REST : `identifiant:mot de passe`.
SECRET_CATEGORY_INPUTS["api_basic"] = USER_TOKEN
# Et pour un client OAuth2 (ticket 9f2bbf44) : `identifiant du client:secret du client`,
# l'identifiant en clair à la saisie, le secret masqué ; `imports/rest.py` les sépare au
# premier « : » (l'identifiant n'en contient pas, vérifié à la saisie).
SECRET_CATEGORY_INPUTS["api_oauth2_client"] = USER_TOKEN


def is_known_category(slug: str) -> bool:
    return slug in SECRET_CATEGORIES


def is_personal_category(slug: str) -> bool:
    return slug in PERSONAL_CATEGORIES
