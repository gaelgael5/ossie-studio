import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

// Garde du ticket 10e0e82c : une boucle synchrone sans fin ne s'interrompt pas par le délai
// de vitest (le fil ne rend jamais la main). On compte donc les éléments React créés et on
// lève au-delà d'un plafond : si le défaut revient, le test échoue au lieu de geler vitest.
const guard = vi.hoisted(() => ({ calls: 0, limit: 200_000 }))
vi.mock('react/jsx-dev-runtime', async (original) => {
  const mod = await original<Record<string, (...args: unknown[]) => unknown>>()
  return {
    ...mod,
    jsxDEV: (...args: unknown[]) => {
      guard.calls += 1
      if (guard.calls > guard.limit) throw new Error('BOUCLE SANS FIN : trop d’éléments créés')
      return mod.jsxDEV(...args)
    },
  }
})

import '../i18n'
import { SafeMarkdown, sectionsMentioning } from './SafeMarkdown'

const showGuarded = (markdown: string) => {
  guard.calls = 0
  return render(
    <MemoryRouter>
      <SafeMarkdown markdown={markdown} appLinks />
    </MemoryRouter>,
  )
}

// Chaque ligne non vide doit laisser son texte dans le rendu (marqueurs de titre, de liste
// et de citation mis à part) : c'est la preuve que chaque tour de boucle consomme sa ligne.
const expectEveryLineRendered = (markdown: string, rendered: string) => {
  const flat = rendered.replace(/\s+/g, ' ')
  for (const line of markdown.split('\n')) {
    const text = line.replace(/^\s*(#{1,6}(?=\s|$)|[-*+]\s|\d+[.)]\s|>)?/, '').trim()
    if (text) expect(flat).toContain(text.replace(/\s+/g, ' '))
  }
}

describe('SafeMarkdown', () => {
  it('ne rend jamais de HTML ni de script : tout reste du texte', () => {
    const { container } = render(
      <SafeMarkdown markdown={'# Titre\n\n<script>alert(1)</script> <img src=x onerror=alert(1)>'} />,
    )
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
    expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument()
  })

  it('surligne le nom de l’objet, suit les liens http, signale les ressources non copiées', () => {
    const { container } = render(
      <SafeMarkdown
        markdown={'Le `Order` et la commande Order.\n\n[doc](https://x.org) ![schéma](img/a.png) [local](../a.md)'}
        highlightTerm="Order"
      />,
    )
    expect(container.querySelectorAll('mark')).toHaveLength(2)
    expect(screen.getByRole('link', { name: 'doc' })).toHaveAttribute('href', 'https://x.org')
    expect(screen.queryByRole('link', { name: 'local' })).not.toBeInTheDocument()
    expect(screen.getAllByText('[ressource non copiée]').length).toBe(2)
  })

  it('titres, listes, code', () => {
    const { container } = render(<SafeMarkdown markdown={'## Section\n\n- a\n- b\n\n```\ncode\n```'} />)
    expect(container.querySelector('h4')?.textContent).toBe('Section')
    expect(container.querySelectorAll('li')).toHaveLength(2)
    expect(container.querySelector('pre')?.textContent).toBe('code')
  })

  it('sections où le nom apparaît', () => {
    expect(sectionsMentioning('# A\ntexte\n## B\nvoir Order\n## C\nrien', 'order')).toEqual(['B'])
  })

  it('réponse d’un compagnon : un lien vers l’application s’ouvre sur place (08/12/2026)', () => {
    render(
      <MemoryRouter>
        <SafeMarkdown
          appLinks
          markdown={`[le thème](/themes/perimetre?espace=carto) [absolu](${window.location.origin}/contrats/CTR-A) [ailleurs](https://x.org)`}
        />
      </MemoryRouter>,
    )
    const theme = screen.getByRole('link', { name: 'le thème' })
    expect(theme).toHaveAttribute('href', '/themes/perimetre?espace=carto')
    expect(theme).not.toHaveAttribute('target')
    expect(screen.getByRole('link', { name: 'absolu' })).toHaveAttribute('href', '/contrats/CTR-A')
    expect(screen.getByRole('link', { name: 'ailleurs' })).toHaveAttribute('target', '_blank')
  })

  describe('ligne « # » que ni le titre ni le paragraphe ne prend (ticket 10e0e82c)', () => {
    it.each([
      ['commentaire shell d’un bloc indenté', 'Lancez :\n\n    # installe les dépendances\n    npm install', 'installe les dépendances'],
      ['titre indenté dans une liste', '1. Étape\n   ## Détail', 'Détail'],
      ['« ## » en fin de flux', 'Voici le plan :\n\n## ', 'Voici le plan'],
    ])('%s : le rendu se termine et garde le texte', (_name, markdown, expected) => {
      const { container } = showGuarded(markdown)
      expect(container.textContent).toContain(expected)
      expectEveryLineRendered(markdown, container.textContent ?? '')
    })

    it.each([
      ['dièse seul', '#'],
      ['dièse et espace', '# '],
      ['dièse et tabulation', '#\t'],
      ['dièse entouré de blancs', '   #   '],
      ['sept dièses puis un texte', '####### sept'],
      ['ligne # indentée en dernière ligne', 'texte\n  # fin'],
      ['ligne # indentée en première ligne', '  # début\ntexte'],
    ])('cas limite « %s » : rendu sans boucler, aucune ligne perdue', (_name, markdown) => {
      const { container } = showGuarded(markdown)
      expectEveryLineRendered(markdown, container.textContent ?? '')
    })

    it('texte de 5 000 lignes mêlant ces formes : rendu sans boucler', () => {
      const forms = ['#', '# ', '#\t', '   #   ', '####### sept', '  ## indenté', 'texte', '', '- item']
      const markdown = Array.from({ length: 5000 }, (_, n) => forms[n % forms.length]).join('\n')
      const { container } = showGuarded(markdown)
      expect(container.textContent).toContain('indenté')
      expect(container.textContent).toContain('sept')
    })

    it('réponse en cours qui finit par « ## », puis complétée : titre rendu', () => {
      const { container, rerender } = showGuarded('Voici le plan :\n\n## ')
      expect(container.textContent).toContain('Voici le plan')
      guard.calls = 0
      rerender(
        <MemoryRouter>
          <SafeMarkdown markdown={'Voici le plan :\n\n## Résumé'} appLinks />
        </MemoryRouter>,
      )
      expect(container.querySelector('h4')?.textContent).toBe('Résumé')
    })
  })
})
