import type { KindGenre, KindRow, ProfileItem } from './apiClient'

// Portée des profils, pour les annonces de l'écran (epic droits 55308e93). Le profil
// personnel et le profil propre d'une équipe valent dans TOUS les espaces ; le rattachement
// d'une équipe à un espace s'y ajoute sans rien retirer. Rien ici ne décide d'un droit : le
// serveur reste seul juge, l'écran dit seulement ce que le serveur fera.

// Les actions d'un genre qui écrivent : « voir » (lecture) n'étend jamais un profil.
const WRITE_ACTIONS = new Set(['create', 'update', 'delete'])

export type KindGenres = (KindGenre & { kinds: KindRow[] })[]

/** Les types sur lesquels le profil donne une écriture que ses capacités ne donnent pas
 * (« étend par type »). Le repli de chaque ligne vient du serveur (`fallback` de la ligne,
 * sinon du genre) : aucune correspondance action → capacité n'est recopiée ici. Une clé
 * dont le genre est inconnu (type orphelin) est ignorée : le serveur l'ignore aussi. */
export function extendedKinds(profile: ProfileItem, genres: KindGenres): string[] {
  const out: string[] = []
  for (const [kind, actions] of Object.entries(profile.kind_rights ?? {})) {
    const genre = genres.find((g) => g.genre === kind.split(':')[0])
    if (!genre) continue
    const fallback = genre.kinds.find((row) => row.kind === kind)?.fallback ?? genre.fallback
    const extendsCaps = actions.some(
      (a) => WRITE_ACTIONS.has(a) && !profile.capabilities.includes(fallback[a] ?? ''),
    )
    if (extendsCaps) out.push(genre.typed ? kind.split(':').slice(1).join(':') : genre.genre)
  }
  return out
}

/** Les écritures d'espace que le profil propre d'une équipe donne déjà, partout, et que le
 * profil de son rattachement à un espace ne donne pas. */
export function extraWrites(globalProfile: ProfileItem | undefined, attached: ProfileItem | undefined): string[] {
  if (!globalProfile) return []
  const given = new Set(attached?.capabilities ?? [])
  return (globalProfile.space_writes ?? []).filter((cap) => !given.has(cap))
}
