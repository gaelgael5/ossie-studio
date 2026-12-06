-- Commentaire du commit de la prochaine publication, gardé avec le brouillon : la page
-- de publication et l'agent (primitives get_commit_message / set_commit_message) lisent
-- et écrivent le même texte. Il vit et disparaît avec le brouillon, comme ses décisions ;
-- la publication garde le sien (publications.comment) et le brouillon repart à vide.
ALTER TABLE drafts
    ADD COLUMN commit_message text NOT NULL DEFAULT '',
    ADD CONSTRAINT ck_draft_commit_message CHECK (char_length(commit_message) <= 5000);
