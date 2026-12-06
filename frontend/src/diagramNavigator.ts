// Se repérer dans un diagramme, quel que soit son langage (ArchiMate, BPMN, DMN, séquence,
// classes et entité-relation) : chercher un objet par son nom, le sélectionner, recadrer le
// dessin. Chaque composant urban-* a ses propres `search`, `select` et `fit` (urban-archimate
// 0.6.0, urban-bpmn 0.4.0, urban-dmn 2.0.0, urban-sequence 2.0.0 et urban-class 1.0.0), avec
// des formes qui diffèrent encore un peu : identifiant nommé `cle` ou `id`, libellé nommé
// `libelle` ou `label` ; sélection qui rend un booléen ou une promesse.
// Les écrans ne voient que la forme commune ci-dessous ; la traduction de chaque composant
// est à côté de ses types (`archimateNavigator`, `bpmnNavigator`, `dmnNavigator`,
// `sequenceNavigator`, `classNavigator`). L'interface est `DiagramFrame`.
//
// Objets liés. Un objet d'un diagramme peut être lié à un objet de la cartographie : un
// élément BPMN ou DMN rattaché, le participant d'une séquence, la boîte d'un diagramme de
// classes, l'objet même d'un modèle ArchiMate. Le composant ne cherche que dans ce qu'il
// dessine ; par son délégué `search`, Ossie fait aussi trouver l'objet par le nom de
// l'objet auquel il est lié (`linkedSearch`), et la fenêtre dit lequel (« lié à … »).

/** Un objet trouvé dans le diagramme. */
export interface DiagramMatch {
  /** Ce que prend `select` : l'identifiant de l'objet dans le composant. */
  id: string
  /** Son nom, tel que le diagramme le montre. */
  label: string
  /** Une précision qui distingue deux objets de même nom (clé, identifiant) ; facultative. */
  detail?: string
  /** Le nom de l'objet lié qui correspond au texte cherché, quand il y en a un : c'est par
   *  lui que l'objet a été trouvé si son propre nom ne correspond pas. */
  linked?: string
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
  label: string
  /** Les noms des objets de la cartographie liés à cet objet (absents : `undefined`). */
  linked: (string | undefined)[]
}

/** La recherche d'un diagramme étendue aux objets liés. */
export interface LinkedSearch<C> {
  /** Le délégué `search` à poser sur le composant : les clés à garder, dans l'ordre. */
  delegate: (text: string, candidates: C[]) => string[]
  /** Le nom de l'objet lié à l'objet de cette clé qui correspond au texte, s'il y en a un. */
  linkedName: (key: string, text: string) => string | undefined
}

/** Étend la recherche d'un composant aux objets liés. Le composant garde la main sur ce
 * qu'il trouve lui-même (les objets dont le libellé correspond, dans son ordre) ; viennent
 * ensuite ceux dont seul le nom d'un objet lié correspond, dans l'ordre où il les donne
 * (alphabétique). `read` ramène un candidat du composant à la forme commune. */
export function linkedSearch<C>(read: (candidate: C) => SearchCandidate): LinkedSearch<C> {
  // Les noms liés de chaque objet, tels que vus à la dernière recherche. Le composant
  // propose chaque fois TOUS ses objets : la table ne dépend pas du texte cherché.
  let names = new Map<string, string[]>()
  const matching = (key: string, wanted: string) => names.get(key)?.find((name) => searchForm(name).includes(wanted))
  return {
    delegate: (text, candidates) => {
      const wanted = searchForm(text)
      const read_ = candidates.map(read)
      names = new Map(
        read_.map((c) => {
          const own = searchForm(c.label)
          // Un nom lié égal au libellé n'apprend rien : il n'est ni cherché ni montré.
          const others = c.linked.filter((name): name is string => !!name && searchForm(name) !== own)
          return [c.key, [...new Set(others)]]
        }),
      )
      const found = read_.filter((c) => c.found)
      // Texte vide : le composant trouve déjà tout.
      if (wanted === '') return found.map((c) => c.key)
      const byLink = read_.filter((c) => !c.found && matching(c.key, wanted) !== undefined)
      return [...found, ...byLink].map((c) => c.key)
    },
    linkedName: (key, text) => {
      const wanted = searchForm(text)
      return wanted === '' ? undefined : matching(key, wanted)
    },
  }
}
