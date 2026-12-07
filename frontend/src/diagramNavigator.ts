// Se repérer dans un diagramme, quel que soit son langage (ArchiMate, BPMN, DMN, séquence,
// classes et entité-relation) : chercher un objet par son nom, le sélectionner, recadrer le
// dessin. Chaque composant urban-* a ses propres `search`, `select` et `fit` (urban-archimate
// 0.6.0, urban-bpmn 0.4.0, urban-dmn 3.0.1, urban-sequence 2.0.0 et urban-class 1.0.1), avec
// des formes qui diffèrent encore un peu : identifiant nommé `cle` ou `id`, libellé nommé
// `libelle` ou `label` ; sélection qui rend un booléen ou une promesse.
// Les écrans ne voient que la forme commune ci-dessous ; la traduction de chaque composant
// est à côté de ses types (`archimateNavigator`, `bpmnNavigator`, `dmnNavigator`,
// `sequenceNavigator`, `classNavigator`). L'interface est `DiagramFrame`.
//
// Libellé et code. Chaque objet trouvé a un libellé et un code (sa clé dans le composant).
// Gael : « ils doivent au moins avoir une clef → code et un label ». Une relation sans nom
// (un flux BPMN, une relation ArchiMate…), que le composant libelle de sa seule clé, prend
// ici le libellé « source → cible » ; on la trouve par lui, et sa clé reste son code. Une clé
// qui n'est qu'un identifiant interne au composant (message, note ou bloc d'une séquence)
// n'est pas montrée : ce n'est le code de rien pour la personne.
//
// Objets liés. Un objet d'un diagramme peut être lié à un objet de la cartographie : un
// élément BPMN ou DMN rattaché, le participant d'une séquence, la boîte d'un diagramme de
// classes, l'objet même d'un modèle ArchiMate. Le composant ne cherche que dans ce qu'il
// dessine ; par son délégué `search`, Ossie fait aussi trouver l'objet (`linkedSearch`) :
// - par le nom de l'objet auquel il est lié — la fenêtre dit lequel (« lié à … ») ;
// - par le nom d'un objet que la cartographie relie à celui-là par une relation, dessiné ou
//   non (« relié à … ») : taper « CRM » trouve la tâche dont l'objet utilise l'application
//   CRM. Ces noms viennent du serveur (`RelatedNames`), une fois par diagramme ouvert.

/** Un objet trouvé dans le diagramme. */
export interface DiagramMatch {
  /** Ce que prend `select` : l'identifiant de l'objet dans le composant. */
  id: string
  /** Son nom, tel que le diagramme le montre. */
  label: string
  /** Son code : sa clé dans le composant, quand elle diffère du libellé et n'est pas un
   *  identifiant interne. Distingue deux objets de même nom. */
  detail?: string
  /** Le nom de l'objet lié qui correspond au texte cherché, quand il y en a un : c'est par
   *  lui que l'objet a été trouvé si son propre nom ne correspond pas. */
  linked?: string
  /** Le nom d'un objet relié par une relation de la cartographie, quand c'est par lui seul
   *  que l'objet a été trouvé (ni son nom ni celui de l'objet lié ne correspondent). */
  related?: string
}

export interface DiagramNavigator {
  /** Les objets dont le nom correspond au texte (casse et accents ignorés) ; ne change rien
   *  au diagramme. Un texte vide les liste tous. */
  search(text: string): Promise<DiagramMatch[]>
  /** Sélectionne l'objet et l'amène à l'écran. `false` : il n'est plus dans le diagramme. */
  select(id: string): boolean | Promise<boolean>
  /** Centre le dessin dans sa zone, à une taille lisible. */
  fit(): void
}

/** Appelle `run` ; `false` si le composant refuse (identifiant inconnu, aucun modèle ouvert). */
export function accepted(run: () => void): boolean {
  try {
    run()
    return true
  } catch {
    return false
  }
}

/** Forme de comparaison d'un texte : sans accents, en minuscules, espaces répétés réduits —
 * la règle des composants urban-*. */
export function searchForm(text: string): string {
  return text
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim()
}

/** Ce que la règle commune lit d'un objet proposé au délégué `search` d'un composant. */
export interface SearchCandidate {
  /** La clé de l'objet dans le composant : ce que le délégué rend. */
  key: string
  /** Verdict du composant : son libellé contient le texte. */
  found: boolean
  /** Son libellé pour le composant : son nom, ou sa clé s'il n'en a pas. */
  label: string
  /** Les noms des objets de la cartographie liés à cet objet (absents : `undefined`). */
  linked: (string | undefined)[]
  /** L'objet de la cartographie derrière cet objet du diagramme, tel que le diagramme le
   *  désigne (`cartoObject`) : ses objets reliés sont cherchés aussi. Absent : l'objet du
   *  diagramme n'est lié à rien. */
  object?: string
  /** Pour une relation : les clés, dans le composant, de sa source et de sa cible. */
  ends?: [string | undefined, string | undefined]
  /** Vrai quand sa clé n'est qu'un identifiant interne au composant : elle n'est pas montrée
   *  comme code. */
  internal?: boolean
}

/** Comment un diagramme désigne un objet de la cartographie : `type/CLÉ` quand il en garde le
 * type, sinon la clé seule (elle peut déjà être écrite `type/CLÉ`). Rien sans clé. */
export function cartoObject(key: string | undefined, type?: string): string | undefined {
  if (!key) return undefined
  return type && !key.includes('/') ? `${type}/${key}` : key
}

/** Les noms des objets que la cartographie relie, par une relation, à chacun des objets
 * donnés (désignés comme `SearchCandidate.object`). Voir `useRelatedNames`. */
export type RelatedNames = (objects: string[]) => Promise<Record<string, string[]>>

/** Ce que la règle commune ajoute à ce que le composant dit d'un objet trouvé. */
export interface MatchInfo {
  /** Le libellé donné à une relation sans nom (« source → cible »). */
  label?: string
  /** Voir `SearchCandidate.internal`. */
  internal?: boolean
  /** Voir `DiagramMatch.linked`. */
  linked?: string
  /** Voir `DiagramMatch.related`. */
  related?: string
}

/** La recherche d'un diagramme étendue aux objets liés. */
export interface LinkedSearch<C> {
  /** Le délégué `search` à poser sur le composant : les clés à garder, dans l'ordre. */
  delegate: (text: string, candidates: C[]) => Promise<string[]>
  /** Ce que la règle sait de l'objet de cette clé pour ce texte. */
  describe: (key: string, text: string) => MatchInfo
}

/** Un objet trouvé par un composant, dans la forme commune : son libellé (celui du composant,
 * ou celui de la règle commune pour une relation sans nom), son code quand il en diffère, et
 * ce qui l'a fait trouver. */
export function diagramMatch<C>(key: string, label: string, text: string, linked?: LinkedSearch<C>): DiagramMatch {
  const info = linked?.describe(key, text) ?? {}
  const shown = info.label ?? (label || key)
  const code = info.internal || key === shown ? undefined : key
  return { id: key, label: shown, detail: code, linked: info.linked, related: info.related }
}

/** L'ordre alphabétique des composants : celui du français, les nombres par leur valeur. */
const COLLATOR = new Intl.Collator('fr', { numeric: true, sensitivity: 'base' })

/** Après un échec, le temps laissé avant de redemander les objets reliés au serveur. */
const RELATED_RETRY_MS = 30_000

/** Ce que la règle retient d'un objet entre deux recherches. */
interface Known {
  /** Le libellé montré : celui du composant, ou « source → cible ». */
  label: string
  /** Vrai quand ce libellé est celui de la règle commune. */
  renamed: boolean
  linked: string[]
  object?: string
  internal: boolean
}

/** Étend la recherche d'un composant. Dans l'ordre :
 * 1. les objets que le composant trouve par leur nom, dans son ordre ;
 * 2. ceux dont le nom de l'objet lié correspond ;
 * 3. les relations sans nom que le composant trouve par leur code, ou dont le libellé
 *    « source → cible » correspond, rangées par ce libellé ;
 * 4. ceux dont seul le nom d'un objet relié correspond.
 * Dans les groupes 2 et 4, l'ordre où le composant donne ses objets (alphabétique). `read`
 * ramène un candidat du composant à la forme commune ; sans `related`, les objets reliés ne
 * sont pas cherchés. */
export function linkedSearch<C>(read: (candidate: C) => SearchCandidate, related?: RelatedNames): LinkedSearch<C> {
  // Ce qu'on sait de chaque objet, tel que vu à la dernière recherche. Le composant propose
  // chaque fois TOUS ses objets : la table ne dépend pas du texte cherché.
  let seen = new Map<string, Known>()
  // Les noms reliés, par objet de la cartographie : gardés tant que le diagramme est ouvert
  // (rouvert ou rechargé, la règle est recréée et les redemande).
  const relatedNames = new Map<string, string[]>()
  let loading: Promise<void> = Promise.resolve()
  let retryAt = 0

  // Demande au serveur les objets reliés qu'on n'a pas encore. Les demandes se suivent : une
  // frappe rapide n'en lance pas deux pour les mêmes objets. Un échec n'arrête pas la
  // recherche, qui reste celle des noms du diagramme ; on redemande plus tard.
  const load = (objects: string[]): Promise<void> => {
    loading = loading.then(async () => {
      const missing = [...new Set(objects)].filter((object) => !relatedNames.has(object))
      if (!related || missing.length === 0 || Date.now() < retryAt) return
      try {
        const names = await related(missing)
        for (const object of missing) relatedNames.set(object, names[object] ?? [])
      } catch {
        retryAt = Date.now() + RELATED_RETRY_MS
      }
    })
    return loading
  }

  const know = (all: SearchCandidate[]): Map<string, Known> => {
    const labels = new Map(all.map((c) => [c.key, c.label]))
    return new Map(
      all.map((c) => {
        // Une relation sans nom : le composant n'a que sa clé à montrer.
        const [from, to] = c.ends ?? []
        const unnamed = from !== undefined && to !== undefined && searchForm(c.label) === searchForm(c.key)
        const label = unnamed ? `${labels.get(from) ?? from} → ${labels.get(to) ?? to}` : c.label
        const own = searchForm(label)
        // Un nom lié égal au libellé n'apprend rien : il n'est ni cherché ni montré.
        const others = c.linked.filter((name): name is string => !!name && searchForm(name) !== own)
        const known: Known = {
          label,
          renamed: unnamed,
          linked: [...new Set(others)],
          object: c.object,
          internal: c.internal === true,
        }
        return [c.key, known]
      }),
    )
  }

  const matching = (names: string[] | undefined, wanted: string) =>
    names?.find((name) => searchForm(name).includes(wanted))
  const describe = (known: Known | undefined, wanted: string): MatchInfo => {
    if (!known) return {}
    const info: MatchInfo = {
      ...(known.renamed ? { label: known.label } : {}),
      ...(known.internal ? { internal: true } : {}),
    }
    if (wanted === '') return info
    const linked = matching(known.linked, wanted)
    if (linked !== undefined) return { ...info, linked }
    // Un nom relié ne se dit que s'il est la raison de la présence de l'objet.
    const own = searchForm(known.label)
    if (own.includes(wanted) || known.object === undefined) return info
    const name = matching(
      relatedNames.get(known.object)?.filter((n) => searchForm(n) !== own),
      wanted,
    )
    return name === undefined ? info : { ...info, related: name }
  }

  return {
    delegate: async (text, candidates) => {
      const wanted = searchForm(text)
      const all = candidates.map(read)
      const known = know(all)
      seen = known
      // Texte vide (la fenêtre vient de s'ouvrir) : le composant trouve déjà tout, et les
      // objets reliés se chargent pendant ce temps, sans faire attendre la liste.
      const loaded = load(all.flatMap((c) => (c.object === undefined ? [] : [c.object])))
      if (wanted !== '') await loaded
      const rank = (c: SearchCandidate): number | undefined => {
        const mine = known.get(c.key)
        if (!mine) return undefined
        if (c.found && !mine.renamed) return 0
        const info = describe(mine, wanted)
        if (info.linked !== undefined) return 1
        if (mine.renamed && (c.found || searchForm(mine.label).includes(wanted))) return 2
        return info.related !== undefined ? 3 : undefined
      }
      const ranked = all.map((c) => ({ key: c.key, rank: rank(c) }))
      const group = (wantedRank: number) => ranked.filter((r) => r.rank === wantedRank).map((r) => r.key)
      const shown = (key: string) => known.get(key)?.label ?? key
      const relations = group(2).sort((x, y) => COLLATOR.compare(shown(x), shown(y)) || COLLATOR.compare(x, y))
      return [...group(0), ...group(1), ...relations, ...group(3)]
    },
    describe: (key, text) => describe(seen.get(key), searchForm(text)),
  }
}
