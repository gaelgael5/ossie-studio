import createDOMPurify from 'dompurify'
import { describe, expect, it } from 'vitest'

import { guardSanitizer, isRemoteUrl, withoutRemoteMedia } from './remoteMedia'

// Ticket 06cf8e16 : une image ou une vidéo d'une autre origine que l'application n'est
// jamais chargée par le navigateur du lecteur ; un lien vers son adresse la remplace.
const BASE = 'http://localhost:3000/curation'

describe('isRemoteUrl', () => {
  it.each([
    ['https://example.org/pixel.png?doc=1', true],
    ['//example.org/a.png', true],
    ['http://192.0.2.5/admin/', true],
    ['http://localhost:3001/a.png', true],
    ['/api/assets/logo.png', false],
    ['images/a.png', false],
    ['http://localhost:3000/a.png', false],
    ['data:image/png;base64,AAAA', false],
    ['blob:http://localhost:3000/1234', false],
    ['', false],
  ])('%s → %s', (url, remote) => {
    expect(isRemoteUrl(url, BASE)).toBe(remote)
  })
})

describe('withoutRemoteMedia', () => {
  it('remplace une image, une vidéo et un son distants par des liens, garde les locaux', () => {
    const html =
      '<p><img src="https://example.org/a.png" alt="plan"><img src="/local.png" alt="ici"></p>' +
      '<video controls><source src="https://example.org/v.mp4"></video>' +
      '<audio src="http://192.0.2.7/s.mp3"></audio>' +
      '<img src="/ok.png" srcset="https://example.org/big.png 2x">'
    const out = new DOMParser().parseFromString(withoutRemoteMedia(html, 'text/html', BASE), 'text/html')
    expect([...out.querySelectorAll('img')].map((i) => i.getAttribute('src'))).toEqual(['/local.png'])
    expect(out.querySelector('video, audio')).toBeNull()
    const links = [...out.querySelectorAll('a.remote-media')].map((a) => [a.getAttribute('href'), a.textContent, a.getAttribute('rel')])
    expect(links).toEqual([
      ['https://example.org/a.png', 'plan', 'noopener noreferrer'],
      ['https://example.org/v.mp4', 'https://example.org/v.mp4', 'noopener noreferrer'],
      ['http://192.0.2.7/s.mp3', 'http://192.0.2.7/s.mp3', 'noopener noreferrer'],
      ['https://example.org/big.png', 'https://example.org/big.png', 'noopener noreferrer'],
    ])
  })

  it('une image d’un dessin SVG devient un lien du dessin, à sa place', () => {
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><image x="10" y="20" height="40" xlink:href="https://example.org/i.png"/><image href="#local"/></svg>'
    const out = withoutRemoteMedia(svg, 'text/html', BASE)
    const doc = new DOMParser().parseFromString(out, 'text/html')
    expect(doc.querySelectorAll('image')).toHaveLength(1)
    const link = doc.querySelector('svg a')
    expect(link?.getAttribute('href')).toBe('https://example.org/i.png')
    expect(link?.querySelector('text')?.getAttribute('y')).toBe('40')
  })

  it('une adresse distante qui n’est pas http(s) reste du texte', () => {
    const out = withoutRemoteMedia('<img src="ftp://example.org/a.png">', 'text/html', BASE)
    expect(out).not.toContain('<img')
    expect(out).not.toContain('<a')
    expect(out).toContain('ftp://example.org/a.png')
  })

  it('sans média distant, le balisage est rendu tel quel', () => {
    const html = '<p><img src="/a.png"></p>'
    expect(withoutRemoteMedia(html, 'text/html', BASE)).toBe(html)
  })
})

describe('guardSanitizer', () => {
  it('le nettoyage de DOMPurify rend un lien à la place d’une image distante', () => {
    const purify = createDOMPurify(window)
    guardSanitizer(purify)
    guardSanitizer(purify) // posée une seule fois
    const out = purify.sanitize('<p>Logo : <img src="https://example.org/pixel.png?doc=1" alt="logo"> <img src="/api/a.png"></p>')
    // Le lien inséré passe lui-même par le nettoyage (`target` n'y est pas permis par défaut).
    expect(out).toBe(
      `<p>Logo : <a href="https://example.org/pixel.png?doc=1" rel="noopener noreferrer" class="remote-media">logo</a> <img src="/api/a.png"></p>`,
    )
  })
})
