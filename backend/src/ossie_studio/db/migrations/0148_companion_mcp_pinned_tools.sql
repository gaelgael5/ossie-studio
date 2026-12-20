-- Ticket 8ef749fc (critère 2), décision de Gael du 20/12/2026 : la description et le
-- schéma d'entrée d'un outil d'un MCP supplémentaire sont figés quand l'administrateur
-- le valide. Le moteur ne voit plus que cette version figée ; si le serveur la change
-- ensuite, CET outil est suspendu jusqu'à une nouvelle validation, et l'administrateur
-- le voit.
--
-- Sur chaque outil permis :
-- - `description`, `input_schema` : ce que l'administrateur a validé, servi tel quel au
--   moteur ;
-- - `fingerprint` : empreinte des deux, comparée à ce que le serveur expose à chaque
--   ouverture de session. NULL : pas encore figé ;
-- - `changed_at` : le serveur a changé l'outil après sa validation ; l'outil est
--   suspendu tant que l'administrateur ne l'a pas validé à nouveau.
--
-- Outils validés avant cette migration (NULL partout) : ils sont figés à la première
-- lecture de la liste du serveur, à l'ouverture d'une session. Jusque-là la description
-- était relue en direct à chaque session : la figer sur la première vue ne donne rien de
-- plus au serveur qu'avant, et toute modification ultérieure est détectée.
ALTER TABLE companion_mcp_allowed_tools
    ADD COLUMN description  text,
    ADD COLUMN input_schema jsonb,
    ADD COLUMN fingerprint  text,
    ADD COLUMN changed_at   timestamptz;

-- La dernière liste lue par un administrateur pour un mode d'accès : ce qu'il a eu sous
-- les yeux en cochant. Enregistrer les outils fige ce qui est ici, et non ce que le
-- serveur dirait au moment de l'enregistrement.
CREATE TABLE companion_mcp_tool_reads (
    server_id    uuid NOT NULL REFERENCES companion_mcp_servers (id) ON DELETE CASCADE,
    mode         text NOT NULL,
    name         text NOT NULL,
    description  text NOT NULL,
    input_schema jsonb NOT NULL,
    fingerprint  text NOT NULL,
    read_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (server_id, mode, name),
    CONSTRAINT ck_companion_mcp_tool_read_mode CHECK (mode IN ('individual', 'global'))
);
