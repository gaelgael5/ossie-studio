import type { ConditionState } from '../apiClient'
import type { Value } from './valueRules'

// Les modifications en attente de l'onglet Valeurs, tenues à part de la liste du serveur
// (ticket 24b501cf). Avant, un seul état portait les deux, recopié depuis la lecture à
// chaque liste différente : une écriture venue d'ailleurs (compagnon, import, autre onglet)
// effaçait sans rien dire tout ce qui attendait « Enregistrer ».
//
// La table est maintenant dérivée : la liste du serveur telle qu'elle vient d'être lue,
// puis les modifications en attente, rattachées à leur valeur par une identité qui ne
// dépend pas du rang. « Enregistrer » envoie toujours la liste entière ; bâtie ainsi, elle
// contient ce qui a été écrit ailleurs entre-temps.
//
// Écarté : garder l'ancien état tel quel tant qu'il est modifié — la liste envoyée,
// bâtie sur l'ancienne lecture, supprimerait la valeur venue d'ailleurs.

/** Une ligne de la table : une valeur du serveur, modifiée ou non, ou une valeur nouvelle. */
export interface Row {
  uid: string
  value: Value
  // Rang dans les valeurs enregistrées ; null : valeur nouvelle.
  origin: number | null
  modified: boolean
  deleted: boolean
  /** Les propriétés cachées par leur condition d'affichage (ticket b808461a) : une
   *  cellule vide dans la liste. */
  conditions?: ConditionState
  /** Modifiée ou supprimée ici, et changée ailleurs depuis : `changed`, le serveur en porte
   *  une autre version ; `removed`, il ne l'a plus (l'enregistrer la recréerait). */
  elsewhere?: 'changed' | 'removed'
}

/** Une valeur lue du serveur, avec son identité. */
export interface ServerRow {
  uid: string
  value: Value
  conditions?: ConditionState
}

/** Une modification en attente d'une valeur du serveur. */
interface Change {
  /** La valeur saisie ; absente : supprimée sans avoir été modifiée. */
  value?: Value
  deleted: boolean
  /** La valeur du serveur que la personne avait sous les yeux en modifiant : si le serveur
   *  en porte une autre depuis, la valeur a aussi changé ailleurs. */
  base: Value
  conditions?: ConditionState
}

interface Added {
  uid: string
  value: Value
  conditions?: ConditionState
}

export interface Pending {
  /** Par identité de la valeur du serveur. */
  changes: ReadonlyMap<string, Change>
  /** Les valeurs nouvelles, dans l'ordre de leur ajout. */
  added: readonly Added[]
  /** La liste du serveur à la première modification en attente : une autre liste depuis,
   *  c'est qu'elle a changé ailleurs pendant la saisie. */
  since?: readonly Value[]
}

export const NOTHING: Pending = { changes: new Map(), added: [] }

/** La valeur ouverte dans le panneau : son identité (null : nouvelle) et, pour une valeur
 *  du serveur, ce que le serveur en disait à l'ouverture. */
export interface Target {
  uid: string | null
  base?: Value
}

/** Une forme du contenu qui ne dépend pas de l'ordre des propriétés. */
function canonical(value: unknown): string {
  return JSON.stringify(value, (_name, part: unknown) =>
    part && typeof part === 'object' && !Array.isArray(part)
      ? Object.fromEntries(Object.entries(part).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : part,
  )
}

/**
 * Les valeurs du serveur avec une identité stable d'une relecture à l'autre : la clé du
 * modèle quand il en a une, le contenu de la valeur sinon. Le rang ne convient pas : une
 * valeur insérée avant décale toutes les suivantes, et la saisie ouverte s'appliquait à la
 * voisine. Deux valeurs de même identité (clé en double, valeurs identiques d'un
 * référentiel sans clé) sont départagées par leur ordre d'apparition.
 * Les conditions d'affichage, rendues par rang, suivent leur valeur.
 */
export function serverRows(values: Value[], conditions: ConditionState[] | undefined, key: string[]): ServerRow[] {
  const seen = new Map<string, number>()
  return values.map((value, rank) => {
    const identity = canonical(key.length > 0 ? key.map((name) => value[name] ?? null) : value)
    const occurrence = seen.get(identity) ?? 0
    seen.set(identity, occurrence + 1)
    return { uid: `o${occurrence}:${identity}`, value, conditions: conditions?.[rank] }
  })
}

/** La table : la liste du serveur, puis ce qui est en attente par-dessus. */
export function mergeRows(server: ServerRow[], pending: Pending): Row[] {
  const present = new Set<string>()
  const rows: Row[] = server.map((row, origin) => {
    present.add(row.uid)
    const change = pending.changes.get(row.uid)
    if (!change) return { uid: row.uid, value: row.value, origin, modified: false, deleted: false, conditions: row.conditions }
    return {
      uid: row.uid,
      value: change.value ?? row.value,
      origin,
      modified: change.value !== undefined,
      deleted: change.deleted,
      conditions: change.conditions ?? row.conditions,
      elsewhere: canonical(change.base) === canonical(row.value) ? undefined : 'changed',
    }
  })
  for (const [uid, change] of pending.changes) {
    // Supprimée ici et disparue du serveur : plus rien à faire. Modifiée ici : la saisie
    // n'est pas jetée, elle reste à l'écran avec son repère.
    if (present.has(uid) || change.deleted || change.value === undefined) continue
    rows.push({ uid, value: change.value, origin: null, modified: true, deleted: false, conditions: change.conditions, elsewhere: 'removed' })
  }
  for (const added of pending.added) {
    rows.push({ uid: added.uid, value: added.value, origin: null, modified: true, deleted: false, conditions: added.conditions })
  }
  return rows
}

/** Ce qui est en attente après une saisie. `values` : la liste lue du serveur, repère posé à
 *  la première modification. Plus rien en attente : on repart de zéro, repère compris. */
export function settled(next: Pending, values: readonly Value[] | undefined): Pending {
  if (next.changes.size === 0 && next.added.length === 0) return NOTHING
  return { ...next, since: next.since ?? values }
}

/**
 * La saisie du panneau appliquée à sa valeur. Rend `null` quand la valeur ouverte n'existe
 * plus nulle part (supprimée ailleurs, ou remplacée dans un référentiel sans clé) : rien
 * n'est écrit, surtout pas sur une autre ligne.
 */
export function withApplied(
  pending: Pending,
  server: ServerRow[],
  target: Target,
  draft: Value,
  conditions: ConditionState | undefined,
  newUid: () => string,
): Pending | null {
  const { uid } = target
  if (uid === null) return { ...pending, added: [...pending.added, { uid: newUid(), value: draft, conditions }] }
  if (pending.added.some((added) => added.uid === uid)) {
    const added = pending.added.map((a) => (a.uid === uid ? { ...a, value: draft, conditions: conditions ?? a.conditions } : a))
    return { ...pending, added }
  }
  const current = server.find((row) => row.uid === uid)
  const previous = pending.changes.get(uid)
  const changes = new Map(pending.changes)
  if (current) {
    // `base` : ce que la personne avait sous les yeux en ouvrant le panneau. Rouvrir une
    // valeur changée ailleurs puis l'appliquer, c'est garder sa saisie en le sachant.
    changes.set(uid, { value: draft, deleted: false, base: target.base ?? current.value, conditions: conditions ?? previous?.conditions })
    return { ...pending, changes }
  }
  if (previous) {
    // Modifiée ici, supprimée ailleurs : appliquée de nouveau, c'est une valeur nouvelle.
    changes.delete(uid)
    return { ...pending, changes, added: [...pending.added, { uid: newUid(), value: draft, conditions: conditions ?? previous.conditions }] }
  }
  return null
}

// Décision de Gael (9 décembre 2026, ticket 24b501cf) : une valeur en conflit (modifiée ou
// supprimée ici, et changée ou supprimée ailleurs) ne part pas sans que la personne ait
// choisi, valeur par valeur, sa version ou celle du serveur — « Enregistrer » attend ce
// choix. Écarté : fusionner avec un simple avis (ce qui était en place) ; la liste envoyée
// écrasait alors la version venue d'ailleurs dès qu'on enregistrait sans avoir regardé.

/** Le conflit de `uid` tranché pour la version de la personne. Changée ailleurs : sa
 *  modification (ou sa suppression) est gardée, rapportée à la version que le serveur porte
 *  maintenant. Supprimée ailleurs : sa saisie devient une valeur nouvelle, que
 *  l'enregistrement recréera. */
export function withMineKept(pending: Pending, server: ServerRow[], uid: string, newUid: () => string): Pending {
  const change = pending.changes.get(uid)
  if (!change) return pending
  const current = server.find((row) => row.uid === uid)
  const changes = new Map(pending.changes)
  if (current) {
    changes.set(uid, { ...change, base: current.value })
    return { ...pending, changes }
  }
  changes.delete(uid)
  if (change.value === undefined) return { ...pending, changes }
  return { ...pending, changes, added: [...pending.added, { uid: newUid(), value: change.value, conditions: change.conditions }] }
}

/** Le conflit de `uid` tranché pour la version du serveur : la modification en attente est
 *  abandonnée ; la ligne montre la valeur du serveur, ou disparaît si elle n'y est plus. */
export function withServerTaken(pending: Pending, uid: string): Pending {
  if (!pending.changes.has(uid)) return pending
  const changes = new Map(pending.changes)
  changes.delete(uid)
  return { ...pending, changes }
}

/** « Supprimer » du panneau : une valeur nouvelle disparaît, une valeur du serveur est
 *  marquée (elle part à l'enregistrement). */
export function withRemoved(pending: Pending, server: ServerRow[], target: Target): Pending {
  const { uid } = target
  if (uid === null) return pending
  if (pending.added.some((added) => added.uid === uid)) {
    return { ...pending, added: pending.added.filter((added) => added.uid !== uid) }
  }
  const current = server.find((row) => row.uid === uid)
  const previous = pending.changes.get(uid)
  const changes = new Map(pending.changes)
  if (current) {
    changes.set(uid, { ...previous, deleted: true, base: previous?.base ?? target.base ?? current.value })
  } else {
    changes.delete(uid)
  }
  return { ...pending, changes }
}

/**
 * Bug C13 : ce qui attend encore au retour d'un enregistrement réussi, une fois la liste
 * relue (`server`, `values`). `sent` : ce qui attendait au départ, et que la liste envoyée
 * portait. Seul ce qui est parti tel quel cesse d'attendre ; ce que la personne a appliqué
 * pendant l'envoi reste, rapporté à la liste relue (une valeur ajoutée puis modifiée
 * pendant l'envoi devient la modification de la valeur désormais enregistrée). Ainsi la
 * table ne montre jamais deux fois une valeur ajoutée.
 */
export function withoutSent(
  current: Pending,
  sent: Pending,
  server: ServerRow[],
  values: readonly Value[],
  newUid: () => string,
): Pending {
  // La valeur que l'enregistrement a écrite, retrouvée dans la liste relue.
  const written = (value: Value) => server.find((row) => canonical(row.value) === canonical(value))
  const changes = new Map<string, Change>()
  const added: Added[] = []
  const change = (row: ServerRow, value: Value | undefined, deleted: boolean, conditions?: ConditionState) =>
    changes.set(row.uid, { value, deleted, base: row.value, conditions })
  for (const [uid, now] of current.changes) {
    const was = sent.changes.get(uid)
    if (was === now) continue
    if (was === undefined) {
      // Appliquée pendant l'envoi, sur une valeur que l'enregistrement n'a pas touchée.
      changes.set(uid, now)
      continue
    }
    if (was.deleted) {
      // Supprimée par l'enregistrement : une saisie appliquée depuis devient une valeur nouvelle.
      if (!now.deleted && now.value !== undefined) added.push({ uid: newUid(), value: now.value, conditions: now.conditions })
      continue
    }
    // Modifiée de nouveau pendant l'envoi : rapportée à la version enregistrée.
    const row = was.value !== undefined ? written(was.value) : undefined
    if (row) change(row, now.value, now.deleted, now.conditions)
    else changes.set(uid, now)
  }
  for (const now of current.added) {
    const was = sent.added.find((a) => a.uid === now.uid)
    if (was === now) continue
    const row = was ? written(was.value) : undefined
    if (row) change(row, now.value, false, now.conditions)
    else added.push(now)
  }
  for (const was of sent.added) {
    // Ajoutée, envoyée, puis supprimée pendant l'envoi : la valeur enregistrée est à supprimer.
    if (current.added.some((a) => a.uid === was.uid)) continue
    const row = written(was.value)
    if (row && !changes.has(row.uid)) change(row, undefined, true, was.conditions)
  }
  if (changes.size === 0 && added.length === 0) return NOTHING
  return { changes, added, since: values }
}
