-- Un seul index (ticket ae14a99b, epic « Index des documents et validation avant
-- publication ») : l'Explorateur raw lit l'index des documents. Sa table propre, un
-- cache dérivé de Git, disparaît ; rien à reprendre.
DROP TABLE IF EXISTS raw_explorer_index;
