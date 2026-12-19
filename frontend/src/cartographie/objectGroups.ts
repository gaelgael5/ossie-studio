import type { CartoObjectSummary, CartoRef } from '../apiClient'

// Regrouper des documents de détail (séquences…) par l'objet de la cartographie qu'ils
// détaillent (Gael, 19/12/2026) : « si les objets rattachés ont des relations dans lesquelles
// ils sont cible, il faut les regrouper dans l'objet de carto qui est dans la source ».
//
// Règles :
// - un groupe par objet rattaché ; l'objet cible d'une relation se range sous l'objet source,
//   de proche en proche (toutes les relations, quel que soit leur type) ;
// - un objet cible de plusieurs sources paraît sous chacune ;
// - une boucle de relations s'arrête au premier objet déjà sur le chemin ; un groupe dont tous
//   les parents sont dans une boucle devient une racine, pour que rien ne disparaisse ;
// - seuls paraissent les objets qui mènent à au moins un document (un sous-groupe vide, le
//   retour d'une boucle, est omis) ;
// - un objet se montre par son libellé (`name`), sa clé à défaut.

export interface ObjectGroup<T> {
  ref: CartoRef
  label: string
  typeTitle: string
  /** Les documents rattachés directement à cet objet. */
  items: T[]
  children: ObjectGroup<T>[]
  /** Le nombre de documents du groupe et de ses sous-groupes (chacun compté une fois). */
  count: number
}

export interface ObjectGrouping<T> {
  groups: ObjectGroup<T>[]
  /** Les documents rattachés à rien. */
  loose: T[]
}

/** Pour chaque objet, les objets sources des relations dont il est la cible. */
export function relationSources(objects: readonly CartoObjectSummary[]): Map<CartoRef, CartoRef[]> {
  const out = new Map<CartoRef, CartoRef[]>()
  for (const o of objects) {
    if (!o.is_relation || !o.source || !o.target || o.source === o.target) continue
    const list = out.get(o.target) ?? []
    if (!list.includes(o.source)) list.push(o.source)
    out.set(o.target, list)
  }
  return out
}

/** L'objet et tous ceux qui le contiennent par relation (sources, puis leurs sources…). */
export function ancestorsOf(ref: CartoRef, sources: Map<CartoRef, CartoRef[]>): CartoRef[] {
  const seen = new Set<CartoRef>([ref])
  const queue = [ref]
  while (queue.length > 0) {
    for (const parent of sources.get(queue.shift()!) ?? []) {
      if (!seen.has(parent)) {
        seen.add(parent)
        queue.push(parent)
      }
    }
  }
  return [...seen]
}

export function groupByObject<T>(
  items: readonly T[],
  attachedTo: (item: T) => CartoRef | null,
  objects: readonly CartoObjectSummary[],
  compare: (a: T, b: T) => number,
): ObjectGrouping<T> {
  const byRef = new Map(objects.filter((o) => !o.is_relation).map((o) => [o.ref, o]))
  const sources = relationSources(objects)
  const direct = new Map<CartoRef, T[]>()
  const loose: T[] = []
  for (const item of items) {
    const ref = attachedTo(item)
    if (ref === null) loose.push(item)
    else direct.set(ref, [...(direct.get(ref) ?? []), item])
  }
  // Les objets à montrer : ceux qui ont des documents et tous ceux qui les contiennent.
  const shown = new Set<CartoRef>()
  for (const ref of direct.keys()) for (const a of ancestorsOf(ref, sources)) shown.add(a)
  const children = new Map<CartoRef, CartoRef[]>()
  for (const ref of shown) {
    for (const parent of sources.get(ref) ?? []) {
      if (shown.has(parent)) children.set(parent, [...(children.get(parent) ?? []), ref])
    }
  }
  const labelOf = (ref: CartoRef) => {
    const o = byRef.get(ref)
    return o ? o.name || o.key : ref.slice(ref.indexOf('/') + 1)
  }
  const byLabel = (a: CartoRef, b: CartoRef) =>
    labelOf(a).localeCompare(labelOf(b), undefined, { sensitivity: 'base' }) || a.localeCompare(b)

  const reached = new Set<CartoRef>()
  const build = (ref: CartoRef, path: Set<CartoRef>): ObjectGroup<T> => {
    reached.add(ref)
    const inner = new Set(path).add(ref)
    // Un sous-groupe sans document (le retour d'une boucle) n'est pas montré.
    const kids = (children.get(ref) ?? [])
      .filter((c) => !inner.has(c))
      .sort(byLabel)
      .map((c) => build(c, inner))
      .filter((g) => g.count > 0)
    const own = [...(direct.get(ref) ?? [])].sort(compare)
    const all = new Set<T>(own)
    const collect = (g: ObjectGroup<T>) => {
      g.items.forEach((i) => all.add(i))
      g.children.forEach(collect)
    }
    kids.forEach(collect)
    const o = byRef.get(ref)
    return { ref, label: labelOf(ref), typeTitle: o?.type_title ?? '', items: own, children: kids, count: all.size }
  }
  const isRoot = (ref: CartoRef) => !(sources.get(ref) ?? []).some((p) => shown.has(p))
  const groups = [...shown].filter(isRoot).sort(byLabel).map((r) => build(r, new Set()))
  // Une boucle sans entrée : son premier objet (par libellé) devient une racine.
  for (const ref of [...shown].sort(byLabel)) {
    if (!reached.has(ref)) groups.push(build(ref, new Set()))
  }
  return { groups, loose: [...loose].sort(compare) }
}
