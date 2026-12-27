import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { describe, expect, it } from 'vitest'
import { BackLink, OriginBack, OriginLink, originLabelKey, safeOrigin, withOrigin } from './origin'

// Retour à l'endroit d'origine (ticket 0a5b6031) : le mécanisme générique.

function Where() {
  const location = useLocation()
  return <output aria-label="adresse">{location.pathname + location.search}</output>
}

function app(at: string) {
  render(
    <MemoryRouter initialEntries={[at]}>
      <Routes>
        <Route
          path="/documentation"
          element={
            <>
              <OriginBack />
              <OriginLink to="/contrats/CTR-A?document=guide">ouvrir</OriginLink>
              <Where />
            </>
          }
        />
        <Route
          path="/contrats/:key"
          element={
            <>
              <OriginBack />
              <OriginLink to="/cartographie/objets/x">plus loin</OriginLink>
              <Where />
            </>
          }
        />
        <Route
          path="/cartographie/objets/:ref"
          element={
            <>
              <OriginBack />
              <Where />
            </>
          }
        />
        <Route
          path="/cartographie/modeles/:slug"
          element={
            <>
              <BackLink to="/cartographie/modeles">← Diagrammes</BackLink>
              <Where />
            </>
          }
        />
        <Route path="/cartographie/modeles" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  )
}

const address = () => screen.getByRole('status', { name: 'adresse' }).textContent

describe('Retour à l’origine — adresses (ticket 0a5b6031)', () => {
  it('seule une adresse de l’application est une origine', () => {
    expect(safeOrigin('/documentation?q=a')).toBe('/documentation?q=a')
    for (const bad of [null, '', 'documentation', 'https://ailleurs.example', '//ailleurs.example', '/\\ailleurs.example']) {
      expect(safeOrigin(bad)).toBeNull()
    }
  })

  // Ticket D22 (epic 0dcc66bc) : un caractère de contrôle passait, et react-router levait
  // pendant le rendu du bouton de retour (page blanche).
  it('une origine qui contient un caractère de contrôle est écartée', () => {
    const fromLink = new URLSearchParams('retour=/%09/example.org/login').get('retour')
    for (const bad of [fromLink, '/\t/example.org/login', '/\n/example.org', '/\r/example.org', '/themes/a\tb', '/themes/\u0000']) {
      expect(safeOrigin(bad), JSON.stringify(bad)).toBeNull()
      expect(withOrigin('/contrats/CTR-A', bad)).toBe('/contrats/CTR-A')
    }
    for (const good of ['/documentation?q=a', '/thèmes/été', '/themes/a%20b', '/documentation?retour=%2Fthemes']) {
      expect(safeOrigin(good)).toBe(good)
    }
  })

  it('un lien dont le retour contient une tabulation : l’écran s’affiche, sans retour à l’origine', () => {
    render(
      <MemoryRouter initialEntries={['/themes/x?retour=/%09/example.org/login']}>
        <Routes>
          <Route
            path="*"
            element={
              <>
                <OriginBack />
                <p>écran</p>
              </>
            }
          />
        </Routes>
      </MemoryRouter>,
    )
    expect(screen.getByText('écran')).toBeInTheDocument()
    expect(screen.queryByRole('link')).toBeNull()
  })

  it('l’origine s’ajoute aux paramètres de l’adresse, sans toucher aux autres ni à l’ancre', () => {
    expect(withOrigin('/contrats/CTR-A', '/documentation?nature=raw_copy&doc=a/b')).toBe(
      '/contrats/CTR-A?retour=%2Fdocumentation%3Fnature%3Draw_copy%26doc%3Da%2Fb',
    )
    expect(withOrigin('/contrats/CTR-A?document=guide#haut', '/documentation')).toBe(
      '/contrats/CTR-A?document=guide&retour=%2Fdocumentation#haut',
    )
    // Sans origine valable, l'adresse ne change pas.
    expect(withOrigin('/contrats/CTR-A', 'https://ailleurs.example')).toBe('/contrats/CTR-A')
    expect(withOrigin('/contrats/CTR-A', null)).toBe('/contrats/CTR-A')
  })

  it('le nom d’une origine vient de son chemin', () => {
    expect(originLabelKey('/documentation?doc=a')).toBe('navDocumentation')
    expect(originLabelKey('/documentations')).toBeNull()
    expect(originLabelKey('/themes/parcours-client?q=crm')).toBe('navThemes')
    expect(originLabelKey('/ailleurs')).toBeNull()
  })
})

describe('Retour à l’origine — écrans (ticket 0a5b6031)', () => {
  it('un écran ouvert depuis son menu n’a pas de retour à l’origine', () => {
    app('/contrats/CTR-A')
    expect(screen.queryByRole('link', { name: /←/ })).not.toBeInTheDocument()
  })

  it('le lien retient l’écran et sa vue ; le retour y ramène, vue comprise', async () => {
    app('/documentation?nature=raw_copy&doc=architecture/guide')
    await userEvent.click(screen.getByRole('link', { name: 'ouvrir' }))
    expect(address()).toBe('/contrats/CTR-A?document=guide&retour=%2Fdocumentation%3Fnature%3Draw_copy%26doc%3Darchitecture%2Fguide')
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe('/documentation?nature=raw_copy&doc=architecture/guide')
  })

  it('après un rechargement sur l’écran ouvert, le retour est le même', () => {
    app('/contrats/CTR-A?document=guide&retour=%2Fdocumentation%3Fnature%3Draw_copy')
    expect(screen.getByRole('link', { name: '← Documentation' })).toHaveAttribute('href', '/documentation?nature=raw_copy')
  })

  it('les retours s’enchaînent : une origine garde la sienne', async () => {
    app('/documentation?q=a')
    await userEvent.click(screen.getByRole('link', { name: 'ouvrir' }))
    await userEvent.click(screen.getByRole('link', { name: 'plus loin' }))
    // Un écran sans nom ici : « Retour ».
    await userEvent.click(screen.getByRole('link', { name: '← Retour' }))
    expect(address()).toBe('/contrats/CTR-A?document=guide&retour=%2Fdocumentation%3Fq%3Da')
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe('/documentation?q=a')
  })

  it('une origine hors de l’application est ignorée', () => {
    app('/contrats/CTR-A?retour=https%3A%2F%2Failleurs.example')
    expect(screen.queryByRole('link', { name: /←/ })).not.toBeInTheDocument()
  })

  it('un écran qui a déjà son bouton de retour : il ramène à l’origine, sinon reste ce qu’il était', async () => {
    app('/cartographie/modeles/m1')
    await userEvent.click(screen.getByRole('link', { name: '← Diagrammes' }))
    expect(address()).toBe('/cartographie/modeles')
  })

  it('le même bouton, l’écran ouvert depuis la Documentation', async () => {
    app('/cartographie/modeles/m1?retour=%2Fdocumentation%3Fq%3Da')
    expect(screen.queryByRole('link', { name: '← Diagrammes' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: '← Documentation' }))
    expect(address()).toBe('/documentation?q=a')
  })
})
