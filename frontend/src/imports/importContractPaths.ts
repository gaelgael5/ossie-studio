// Adresse et droits de la page « Connecteurs Imports » du menu Réglages (ticket
// 7b164d3f), partagés par le menu, le routage et la page.

export const IMPORT_CONTRACTS_PATH = '/connecteurs-imports'

/** Les capacités qui permettent de voir les contrats d'import : une seule suffit (celles
 * qui protègent les imports, référentiels ou cartographie). */
export const IMPORT_CONTRACTS_READ = ['referentiels:read', 'cartographie:read']

/** … et de les écrire (ajouter, remplacer, supprimer). */
export const IMPORT_CONTRACTS_WRITE = ['referentiels:write', 'cartographie:write']
