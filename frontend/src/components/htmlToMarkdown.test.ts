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
