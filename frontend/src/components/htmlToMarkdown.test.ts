import { describe, expect, it } from 'vitest'
import { htmlToMarkdown, looksLikeHtml, markdownFromClipboard } from './htmlToMarkdown'

// Un collage HTML dans une description Markdown (Gael, 18/12/2026). Textes d'une boutique.

const clip = (data: Record<string, string>) => ({ getData: (type: string) => data[type] ?? '' })

describe('HTML collé dans une description Markdown', () => {
  it('une note à `<br/>` : chaque balise devient un retour à la ligne, le Markdown déjà là reste', () => {
    expect(htmlToMarkdown('Commande validée.<br/>Le paiement est **requis**<br/><br/>avant l’envoi.', { keepLines: true })).toBe(
      'Commande validée.\nLe paiement est **requis**\n\navant l’envoi.',
    )
  })

  it('une page : titres, paragraphes, gras, italique, code, liens, listes', () => {
    const html =
      '<h2>Livraison</h2><p>La commande part <b>sous 48 h</b>, <i>hors fériés</i>.</p>' +
      '<ul><li>Suivi par <code>GET /commandes</code></li><li><a href="https://example.com/aide">Aide</a></li></ul>' +
      '<ol><li>Payer</li><li>Recevoir</li></ol>'
    expect(htmlToMarkdown(html)).toBe(
      '## Livraison\n\nLa commande part **sous 48 h**, *hors fériés*.\n\n- Suivi par `GET /commandes`\n- [Aide](https://example.com/aide)\n\n1. Payer\n2. Recevoir',
    )
  })

  it('un lien `javascript:` garde son texte, sans le lien ; un script disparaît', () => {
    expect(htmlToMarkdown('<a href="javascript:alert(1)">ici</a><script>alert(2)</script>')).toBe('ici')
  })

  it('le presse-papiers : HTML d’abord, puis un texte brut à balises ; rien sinon', () => {
    expect(markdownFromClipboard(clip({ 'text/html': '<p><strong>Prix</strong> TTC</p>', 'text/plain': 'Prix TTC' }))).toBe('**Prix** TTC')
    expect(markdownFromClipboard(clip({ 'text/plain': 'a<br>b' }))).toBe('a\nb')
    expect(markdownFromClipboard(clip({ 'text/plain': 'prix < 10 et <nom> à remplir' }))).toBeNull()
    expect(looksLikeHtml('stock -> caisse')).toBe(false)
  })
})

// Ticket E11 (epic 0dcc66bc) : un éditeur de code met dans le presse-papiers le texte brut et
// un HTML de mise en couleur (une `<div>` par ligne, le texte dans des `<span>`). Ce HTML
// n'apporte aucune mise en page : le texte brut est collé tel quel.
describe('collage depuis un éditeur de code (ticket E11)', () => {
  const colored = (lines: string[]) =>
    '<meta charset="utf-8"><div style="color: #ccc; white-space: pre;">' +
    lines.map((line) => (line ? `<div><span style="color: #9cdcfe;">${line}</span></div>` : '<br>')).join('') +
    '</div>'

  it('une liste imbriquée et une ligne de calcul : le texte brut, inchangé', () => {
    const plain = '- parent\n  - enfant\n\nprix_ht * 1.2 et total_ttc * 2'
    const html =
      '<meta charset="utf-8"><div style="white-space: pre;">' +
      '<div><span>- parent</span></div><div><span>  - enfant</span></div><br>' +
      '<div><span>prix_ht * 1.2 et total_ttc * 2</span></div></div>'
    expect(markdownFromClipboard(clip({ 'text/html': html, 'text/plain': plain }))).toBe(plain)
  })

  it('une seule ligne : le texte brut', () => {
    const plain = 'total_ttc = prix_ht * 1.2'
    expect(markdownFromClipboard(clip({ 'text/html': colored([plain]), 'text/plain': plain }))).toBe(plain)
  })

  it('une indentation par tabulations : le texte brut', () => {
    const plain = '- livres\n\t- romans\n\t\t- policiers'
    expect(markdownFromClipboard(clip({ 'text/html': colored(plain.split('\n')), 'text/plain': plain }))).toBe(plain)
  })

  it('un bloc de code entre barrières : le texte brut', () => {
    const plain = '```sql\nselect titre\n  from livres\n```'
    expect(markdownFromClipboard(clip({ 'text/html': colored(plain.split('\n')), 'text/plain': plain }))).toBe(plain)
  })

  it('un éditeur qui met le texte dans un `<pre>` coloré : le texte brut', () => {
    const plain = '- parent\n  - enfant'
    const html = '<pre style="background: #222;"><span style="color: #c00;">- parent</span>\n  <span>- enfant</span></pre>'
    expect(markdownFromClipboard(clip({ 'text/html': html, 'text/plain': plain }))).toBe(plain)
  })

  it('un HTML de mise en page reste converti', () => {
    expect(markdownFromClipboard(clip({ 'text/html': '<p><strong>Prix</strong> TTC</p>', 'text/plain': 'Prix TTC' }))).toBe('**Prix** TTC')
    const list = '<ul><li>Payer</li><li>Recevoir</li></ul>'
    expect(markdownFromClipboard(clip({ 'text/html': list, 'text/plain': 'Payer\nRecevoir' }))).toBe('- Payer\n- Recevoir')
  })

  it('un HTML ligne par ligne dont le texte diffère du texte brut reste converti', () => {
    const html = colored(['Commande validée'])
    expect(markdownFromClipboard(clip({ 'text/html': html, 'text/plain': 'autre chose' }))).toBe('Commande validée')
  })

  it('sans texte brut : aucune exception, aucune balise dans le résultat', () => {
    const out = markdownFromClipboard(clip({ 'text/html': colored(['- parent', '  - enfant']) }))
    expect(out).not.toBeNull()
    expect(out).not.toMatch(/[<>]/)
    expect(out).toContain('parent')
    expect(out).toContain('enfant')
  })
})
