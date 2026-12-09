import mermaid from 'mermaid'

// Ticket e19129ab : l'export Mermaid d'un modèle de cartographie
// (`backend/src/ossie_studio/cartographie/export_mermaid.py`) doit rester lisible par
// Mermaid quels que soient les noms saisis (`\`, accent grave, cadre sans titre). Ce test
// fait lire par la bibliothèque `mermaid` du frontend les fichiers d'or que le test du
// backend compare à ce que le serveur écrit (`backend/tests/fixtures/export_mermaid/`).

const golden = import.meta.glob('../../backend/tests/fixtures/export_mermaid/*.mmd', {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>

const files = Object.entries(golden)
  .map(([path, text]) => ({ name: path.split('/export_mermaid/')[1], text }))
  .sort((a, b) => a.name.localeCompare(b.name))

interface FlowDb {
  getVertices(): Map<string, { text?: string }>
  getSubGraphs(): { id: string; title: string }[]
}

// Mermaid met les entités `#92;` de côté avant l'analyse et les rend en `&#92;` au dessin :
// on refait ce chemin pour lire le libellé tel que la personne le verra. La 10 rend `<br/>`
// en `<br>` : ramené à une seule forme pour comparer les deux versions.
function shown(text: string): string {
  const html = text.replace(/ﬂ°°/g, '&#').replace(/ﬂ°/g, '&').replace(/¶ß/g, ';')
  const area = document.createElement('textarea')
  area.innerHTML = html
  return area.value.replace(/<br\/?>/g, '<br>')
}

describe("texte Mermaid de l'export d'un modèle", () => {
  beforeAll(() => {
    mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' })
  })

  it('a des fichiers d’or pour les versions 10 et 11', () => {
    expect(files.map((f) => f.name)).toEqual([
      'libelles_particuliers_v10.mmd',
      'libelles_particuliers_v11.mmd',
    ])
  })

  it.each(files)('$name est lu par Mermaid, les noms restent reconnaissables', async ({ text }) => {
    const parsed = await mermaid.parse(text)
    expect(parsed.diagramType).toMatch(/^flowchart/)
    const db = (await mermaid.mermaidAPI.getDiagramFromText(text)).db as unknown as FlowDb
    const labels = [...db.getVertices().values()].map((v) => shown(v.text ?? ''))
    for (const name of ['\\\\srv01\\partage', 'CORP\\svc-crm', 'Lecteur C:\\', '`crm`']) {
      expect(labels.some((label) => label.startsWith(`${name}<br>`))).toBe(true)
    }
    expect(labels).toContain('M \\ "x" #1 <b> suite<br><small>Composant applicatif</small>')
    expect(db.getSubGraphs().map((s) => s.title.trim())).toEqual(['', ''])
  })
})
