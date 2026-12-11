-- La question à laquelle répond un message du compagnon (ticket b44dd67c, troisième tour
-- de revue de Gael le 11/12/2026) : une réponse suit toujours directement sa question
-- dans le fil, même si un refus « file pleine » a été rangé pendant le tour, entre la
-- question et sa réponse. L'ordre d'écriture (`id`) ne suffit plus à le dire. Sans clé
-- étrangère : une réponse rangée après un vidage (tour qui ne s'est pas rangé à temps)
-- garde sa place à la fin. Les messages d'avant (vide) gardent l'ordre d'écriture.
ALTER TABLE companion_messages ADD COLUMN reply_to bigint;
