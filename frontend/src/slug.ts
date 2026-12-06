// Règle des slugs côté interface — la même que `slugify` de
// `backend/src/ossie_studio/slugs.py` (Gael, 05/12/2026, ticket e5f34151), dans les
// motifs validés par le backend : sources `^[a-z0-9]+(-[a-z0-9]+)*$`,
// secrets `^[a-z0-9][a-z0-9_-]{0,63}$`. On ne produit que l'intersection
// (minuscules, chiffres, tirets simples, 64 caractères au plus) : un slug
// proposé par l'interface est ainsi accepté par TOUS les formulaires.
//
// La règle, dans cet ordre :
// 1. œ, æ et ß s'écrivent en toutes lettres (oe, ae, ss) ;
// 2. décomposition NFKD (« é » → « e » et son accent, « ² » → « 2 », « ﬁ » → « fi »),
//    puis retrait des accents ;
// 3. minuscules ;
// 4. toute suite d'autres caractères (espace, ponctuation, apostrophe typographique,
//    lettre d'un autre alphabet…) devient UN tiret : un caractère non reconnu sépare,
//    il n'est pas supprimé (« Main d’œuvre » → « main-d-oeuvre ») ;
// 5. aucun tiret en bord, 64 caractères au plus, sans tiret final laissé par la coupe.
//
// Les mêmes cas sont vérifiés des deux côtés (`slugCases.json`, lu par `slug.test.ts`
// et par `backend/tests/test_slugs.py`).

export const SLUG_MAX_LENGTH = 64

/**
 * Minuscules sans accents, pour les filtres de liste. Ne fabrique pas de slug : la
 * règle des slugs (`slugify`, `sanitizeSlugInput`) passe par `slugLetters`.
 */
export function asciiLower(value: string): string {
  return value
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
}

// Lettres latines que le retrait des accents ne sait pas écrire en ASCII : écrites en
// toutes lettres avant lui (Gael, 05/12/2026, ticket 8962ed8d : « Main d'œuvre » donne
// « main-d-oeuvre »). Même table dans `backend/src/ossie_studio/slugs.py`.
const LETTERS: Record<string, string> = { œ: 'oe', Œ: 'oe', æ: 'ae', Æ: 'ae', ß: 'ss' }

/**
 * Étapes 1 à 4 de la règle : ce qu'un slug garde d'un texte, tirets de bord compris,
 * sans coupe. Seule source du traitement des caractères : `slugify` et
 * `sanitizeSlugInput` ici ; ailleurs, les clés proposées (`slugify` en majuscules) et le
 * nom technique d'une propriété, à tirets bas (`technicalName`).
 */
export function slugLetters(value: string): string {
  return value
    .replace(/[œŒæÆß]/g, (letter) => LETTERS[letter])
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
}

/** Slug final dérivé d'un libellé : « Clé GitHub (prod) » → « cle-github-prod ». */
export function slugify(label: string): string {
  return slugLetters(label).replace(/^-+/, '').slice(0, SLUG_MAX_LENGTH).replace(/-+$/, '')
}

/**
 * Nettoyage PENDANT la saisie manuelle du slug : la même règle que `slugify`, sauf
 * qu'on garde un tiret final — sinon l'utilisateur ne pourrait jamais taper
 * « mon-slug » (le tiret disparaîtrait à chaque frappe). Les bords sont
 * nettoyés par `finalizeSlug` au moment de l'envoi.
 */
export function sanitizeSlugInput(value: string): string {
  return slugLetters(value).replace(/^-+/, '').slice(0, SLUG_MAX_LENGTH)
}

/** Forme envoyée au serveur : sans tiret en bord. */
export function finalizeSlug(value: string): string {
  return value.replace(/^-+|-+$/g, '')
}
