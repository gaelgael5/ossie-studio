import mermaid from 'mermaid'

// Epic « Diagrammes de classes et de datasets » (docflow dfd37035). Le backend génère le
// texte des diagrammes que dessinera le composant `<urban-class>` : l'entité-relation d'un
// domaine (`domains/diagram.py`) et le diagramme de classes d'un objet raw
// (`sources/class_diagram.py`). Le contrat du composant veut du « Mermaid pur, lisible par
// n'importe quel outil Mermaid » : ce test fait lire par la bibliothèque `mermaid` du
// frontend les fichiers d'or que les tests du backend comparent à ce que le serveur écrit
// (`backend/tests/fixtures/urban_class/`). Le composant lui-même n'est pas chargé ici.

const golden = import.meta.glob('../../backend/tests/fixtures/urban_class/**/*.mmd', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const files = Object.entries(golden)
  .map(([path, text]) => ({ name: path.split('/urban_class/')[1], text }))
  .sort((a, b) => a.name.localeCompare(b.name))

function textOf(name: string): string {
  const file = files.find((f) => f.name === name)
  if (!file) throw new Error(`fichier d'or absent : ${name}`)
  return file.text
}

// Ce que Mermaid a compris d'un texte (sa base interne, lue telle quelle).
interface ClassDb {
  getClasses(): Map<
    string,
    { label: string; annotations: string[]; members: { id: string }[]; methods: unknown[] }
  >
  getRelations(): {
    id1: string
    id2: string
    title?: string
    relationTitle2: string
    relation: { type1: number | string; type2: number | string }
  }[]
}
interface ErDb {
  getEntities(): Map<
    string,
    { alias: string; attributes: { type: string; name: string; keys?: string[]; comment: string }[] }
  >
  getRelationships(): {
    entityA: string
    entityB: string
    roleA: string
    relSpec: { cardA: string; cardB: string }
  }[]
}

async function understood<T>(text: string): Promise<T> {
  const diagram = await mermaid.mermaidAPI.getDiagramFromText(text)
  return diagram.db as unknown as T
}

describe('texte Mermaid généré par le backend pour urban-class', () => {
  beforeAll(() => {
    mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' })
  })

  it('a des fichiers d’or pour les deux genres', () => {
    expect(files.some((f) => f.name.startsWith('er/'))).toBe(true)
    expect(files.some((f) => f.name.startsWith('class/'))).toBe(true)
  })

  it.each(files)('$name est lu par Mermaid', async ({ name, text }) => {
    // Une erreur de syntaxe fait échouer `parse` ; le genre reconnu est celui du dossier
    // (Mermaid 11 dit `er` et `classDiagram`).
    const parsed = await mermaid.parse(text)
    expect(parsed.diagramType).toMatch(name.startsWith('er/') ? /^er$/ : /^class(Diagram)?$/)
  })

  it('entité-relation : Mermaid comprend les entités, les clés et le sens des relations', async () => {
    const db = await understood<ErDb>(textOf('er/expedition.mmd'))
    const entities = db.getEntities()
    expect([...entities.keys()]).toEqual(['Colis', 'Commande', 'Tarif'])
    expect(
      entities.get('Colis')?.attributes.map((a) => [a.type, a.name, (a.keys ?? []).join(',')]),
    ).toEqual([
      ['Integer', 'id', 'PK'],
      ['Integer', 'commande_id', 'FK'],
      ['String', 'pays', 'FK'],
      ['String', 'mode', 'FK'],
    ])
    // `Colis }o--|| Commande` : plusieurs colis (côté gauche) pour une seule commande.
    expect(
      db.getRelationships().map((r) => [r.roleA, r.relSpec.cardB, r.relSpec.cardA]),
    ).toEqual([
      ['colis_commande', 'ZERO_OR_MORE', 'ONLY_ONE'],
      ['colis_tarif', 'ZERO_OR_MORE', 'ONLY_ONE'],
    ])
  })

  it('entité-relation : un nom libre devient un identifiant sûr, le nom reste le libellé', async () => {
    const entities = (await understood<ErDb>(textOf('er/noms_libres.mmd'))).getEntities()
    expect([...entities].map(([id, e]) => [id, e.alias])).toEqual([
      ['Client_web', 'Client web'],
      ['class_', 'class'],
      ['end_', 'end'],
      ['D_1er_essai', '1er essai'],
      ['Ete', 'Été'],
      ['Client_web_2', 'Client-web'],
      ['ONE_', 'ONE'],
      ['Taux', 'Taux \uff05'],
    ])
    // Le nom d'origine d'une colonne renommée est gardé en commentaire.
    expect(entities.get('Client_web')?.attributes[1]).toMatchObject({
      name: 'date_de_creation',
      comment: 'date de création',
    })
  })

  it('classes : Mermaid comprend les attributs, les cardinalités et les libellés', async () => {
    const db = await understood<ClassDb>(textOf('class/commande.mmd'))
    const classes = db.getClasses()
    expect([...classes.keys()]).toEqual(['Commande', 'Client', 'LigneCommande'])
    expect(classes.get('Commande')?.members.map((m) => m.id)).toEqual([
      'string reference',
      'date-time creeeLe',
      'double total',
      'Client client',
      'LigneCommande[] lignes',
    ])
    expect(db.getRelations().map((r) => [r.id1, r.id2, r.relationTitle2, r.title])).toEqual([
      ['Commande', 'Client', '1', 'client'],
      ['Commande', 'LigneCommande', '*', 'lignes'],
    ])
  })

  it('classes : aucun attribut n’est pris pour une méthode ; héritage et externes sont lus', async () => {
    const db = await understood<ClassDb>(textOf('class/noms_et_types.mmd'))
    const classes = db.getClasses()
    for (const one of classes.values()) expect(one.methods).toEqual([])
    expect(classes.get('Facture_client')?.label).toBe('Facture client')
    expect(classes.get('Facture_client')?.members).toHaveLength(11)
    expect(classes.get('Money')?.annotations).toEqual(['external'])
    expect(classes.get('note_')?.label).toBe('note')
    const relations = db.getRelations()
    // Les deux premières relations sont des héritages : la base à gauche, pas de libellé.
    expect(relations.slice(0, 2).map((r) => [r.id1, r.id2, r.title])).toEqual([
      ['Piece', 'Facture_client', undefined],
      ['Auditable', 'Facture_client', undefined],
    ])
    expect(relations[0].relation.type1).not.toBe(relations[2].relation.type2)
    expect(relations).toHaveLength(7)
    // `%` dans un libellé : remplacé côté serveur par le signe pleine chasse.
    expect(classes.get('Taux')?.label).toBe('Taux \uff05')
  })
})
