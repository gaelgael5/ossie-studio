// Se repérer dans un diagramme, quel que soit son langage (ArchiMate, BPMN, DMN, séquence,
// classes et entité-relation) : chercher un objet par son nom, le sélectionner, recadrer le
// dessin. Chaque composant urban-* a ses propres `search`, `select` et `fit` (ajoutés par
// urban-archimate 0.5.0, urban-bpmn 0.3.0, urban-dmn 1.0.0, urban-sequence 1.3.0 et
// urban-class 0.3.0), avec des formes qui diffèrent : identifiant nommé `cle`, `slug`,
// `elementId` ou `id` ; sélection qui rend un booléen, une promesse, ou lève une erreur.
// Les écrans ne voient que la forme commune ci-dessous ; la traduction de chaque composant
// est à côté de ses types (`archimateNavigator`, `bpmnNavigator`, `dmnNavigator`,
// `sequenceNavigator`, `classNavigator`). L'interface est `DiagramFrame`.

/** Un objet trouvé dans le diagramme. */
export interface DiagramMatch {
  /** Ce que prend `select` : l'identifiant de l'objet dans le composant. */
  id: string
  /** Son nom, tel que le diagramme le montre. */
  label: string
  /** Une précision qui distingue deux objets de même nom (clé, identifiant) ; facultative. */
  detail?: string
}

export interface DiagramNavigator {
  /** Les objets dont le nom correspond au texte (casse et accents ignorés) ; ne change rien
   *  au diagramme. */
  search(text: string): DiagramMatch[]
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
