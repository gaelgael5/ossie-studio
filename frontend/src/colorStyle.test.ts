import { renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { ColorStyle, GitSpace } from './apiClient'
import { contrast } from './cartographie/tagPalette'
import { OSSIE_COLORS, styleProblems, styleTokens, tidyColor, useSpaceColorStyle } from './colorStyle'
import cases from './colorStyleCases.json'
import css from './styles.css?raw'

// Styles de couleur (Gael, 28/12/2026). Les cas partagés sont relus par le serveur
// (`backend/tests/test_color_styles.py`) : les deux côtés refusent les mêmes styles.

describe('ce qui rend un style enregistrable', () => {
  it.each(cases.styles)('« $name » $bar $accent $button', ({ problems, ...style }) => {
    expect(styleProblems(style).sort()).toEqual([...problems].sort())
  })

  it('une couleur collée sans dièse ou en majuscules est mise au propre', () => {
    expect(tidyColor(' 003DA6 ')).toBe('#003da6')
    expect(tidyColor('#FCC900')).toBe('#fcc900')
    expect(tidyColor('bleu')).toBe('bleu')
  })
})

/** Des couleurs réparties sur tout le cube : du noir au blanc, vives et ternes. */
const LEVELS = ['00', '33', '55', '77', '88', '99', 'cc', 'ff']
const EVERY = LEVELS.flatMap((r) => LEVELS.flatMap((g) => LEVELS.map((b) => `#${r}${g}${b}`)))

describe('les nuances calculées', () => {
  it('le texte de la barre et de ses cartouches se lit, quelle que soit la barre', () => {
    const unreadable = EVERY.filter((bar) => {
      const c = styleTokens({ bar, accent: '#ffffff', button: '#003da6' })
      return [
        contrast(c['--nav-fg-active'], c['--nav-bg']),
        contrast(c['--nav-fg'], c['--nav-bg']),
        contrast(c['--nav-fg'], c['--nav-chip-bg']),
        contrast(c['--nav-fg-active'], c['--nav-chip-bg']),
        contrast(c['--nav-chip-fg'], c['--nav-chip-bg']),
      ].some((ratio) => ratio < 4.5)
    })
    expect(unreadable).toEqual([])
  })

  it('boutons, liens et pastilles se lisent pour toute couleur de boutons acceptée', () => {
    const accepted = EVERY.filter(
      (button) => styleProblems({ name: 'x', bar: '#000000', accent: '#ffffff', button }).length === 0,
    )
    expect(accepted.length).toBeGreaterThan(100)
    const unreadable = accepted.filter((button) => {
      const c = styleTokens({ bar: '#000000', accent: '#ffffff', button })
      return [
        contrast('#ffffff', c['--primary']),
        contrast('#ffffff', c['--primary-hover']),
        contrast(c['--link'], '#f1f5f7'),
        contrast(c['--chip-fg'], c['--chip-bg']),
      ].some((ratio) => ratio < 4.5)
    })
    expect(unreadable).toEqual([])
  })

  it('une barre claire reçoit un texte foncé, une barre foncée un texte blanc', () => {
    const colors = { accent: '#003da6', button: '#003da6' }
    expect(styleTokens({ bar: '#ffffff', ...colors })['--nav-fg-active']).toBe('#0d1c26')
    expect(styleTokens({ bar: '#003da6', ...colors })['--nav-fg-active']).toBe('#ffffff')
  })
})

describe('les jetons de styles.css', () => {
  const token = (name: string) => new RegExp(`^  ${name}: (.*);$`, 'm').exec(css)?.[1]

  it('un style ne redéfinit que des jetons déclarés', () => {
    expect(Object.keys(styleTokens(OSSIE_COLORS)).filter((name) => token(name) === undefined)).toEqual([])
  })

  it('les couleurs montrées comme celles d’Ossie sont les siennes', () => {
    expect(OSSIE_COLORS).toEqual({ bar: token('--nav-bg'), accent: token('--nav-accent'), button: token('--ossie-primary') })
  })

  it('un élément valide et les diagrammes ne suivent pas la couleur des boutons', () => {
    expect(token('--valid')).toBe('var(--ossie-primary)')
    const block = (selector: string) => css.slice(css.indexOf(`\n${selector} {`)).split('\n}')[0]
    for (const selector of [
      '.badge-ok',
      '.publish-bar-valid',
      '.toast',
      'urban-archimate',
      'urban-bpmn',
      'urban-dmn',
      'urban-sequence',
      'urban-class',
    ]) {
      expect(block(selector), selector).toContain('{')
      expect(block(selector), selector).not.toMatch(/var\(--(primary|primary-hover|chip-bg|chip-fg|link|nav-[a-z-]+)\)/)
    }
    // Les dessins de l'écran (graphes, flux, aperçus) : traits et aplats fixes eux aussi.
    expect(css).not.toMatch(/(?<![\w-])(fill|stroke): ?var\(--(primary|chip-bg|chip-fg)\)/)
  })
})

describe('le style de l’espace choisi', () => {
  const BLUE: ColorStyle = { id: 's1', name: 'Bleu et jaune', bar: '#003da6', accent: '#fcc900', button: '#003da6' }
  const PLUM: ColorStyle = { id: 's2', name: 'Prune', bar: '#2a1230', accent: '#e7a3f5', button: '#86309b' }
  const space = (id: string, color_style: ColorStyle | null) => ({ id, name: id, color_style }) as GitSpace
  const SPACES = [space('romans', BLUE), space('essais', PLUM), space('poches', null)]
  const page = (name = '--nav-bg') => document.documentElement.style.getPropertyValue(name)
  type Props = { authenticated?: boolean; spaces?: GitSpace[]; spaceId: string | null }
  const mount = (initialProps: Props) =>
    renderHook(({ authenticated, spaces, spaceId }: Props) => useSpaceColorStyle(authenticated, spaces, spaceId), {
      initialProps,
    })

  beforeEach(() => localStorage.clear())
  afterEach(() => localStorage.clear())

  it('changer d’espace change les couleurs ; un espace sans style rend celles d’Ossie', () => {
    const view = mount({ authenticated: true, spaces: SPACES, spaceId: 'romans' })
    expect([page(), page('--nav-accent'), page('--primary'), page('--link')]).toEqual([
      '#003da6',
      '#fcc900',
      '#003da6',
      '#003da6',
    ])
    view.rerender({ authenticated: true, spaces: SPACES, spaceId: 'essais' })
    expect([page(), page('--primary')]).toEqual(['#2a1230', '#86309b'])
    view.rerender({ authenticated: true, spaces: SPACES, spaceId: 'poches' })
    expect(document.documentElement.getAttribute('style') ?? '').toBe('')
  })

  it('la page rechargée s’ouvre aux couleurs de l’espace, avant la session et la liste', () => {
    mount({ authenticated: true, spaces: SPACES, spaceId: 'romans' }).unmount()
    expect(page()).toBe('')
    const view = mount({ spaceId: 'romans' })
    expect(page()).toBe('#003da6')
    // La liste lue fait foi : le style a été changé entre-temps.
    view.rerender({ authenticated: true, spaces: [space('romans', PLUM)], spaceId: 'romans' })
    expect(page()).toBe('#2a1230')
  })

  it('après une déconnexion, la page de connexion et son rechargement sont aux couleurs d’Ossie', () => {
    const view = mount({ authenticated: true, spaces: SPACES, spaceId: 'romans' })
    // La liste des espaces reste en mémoire un instant : la session fait foi.
    view.rerender({ authenticated: false, spaces: SPACES, spaceId: 'romans' })
    expect(page()).toBe('')
    view.unmount()
    mount({ spaceId: 'romans' })
    expect(page()).toBe('')
  })

  it('un reste illisible du navigateur est ignoré', () => {
    for (const stored of ['{', 'null', '[]', '{"romans":null}', '{"romans":{"bar":"red","accent":1}}']) {
      localStorage.setItem('ossie.color-styles', stored)
      mount({ spaceId: 'romans' }).unmount()
      const view = mount({ spaceId: 'romans' })
      expect(page(), stored).toBe('')
      view.unmount()
    }
  })
})
