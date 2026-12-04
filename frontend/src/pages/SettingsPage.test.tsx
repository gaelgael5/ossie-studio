import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { SettingsPage } from './SettingsPage'

vi.mock('../hooks', () => ({
  useSession: () => ({ data: { authenticated: true, capabilities: mockCaps.current } }),
}))

const mockCaps: { current: string[] } = { current: [] }

function setup(capabilities: string[]) {
  mockCaps.current = capabilities
  render(
    <MemoryRouter>
      <SettingsPage />
    </MemoryRouter>,
  )
}

afterEach(() => {
  mockCaps.current = []
})

describe('Page « Réglages » (04/12/2026)', () => {
  it('chaque élément selon son droit, rangé par rubrique, avec sa description', async () => {
    await i18n.changeLanguage('fr')
    setup(['settings:read', 'users:read'])
    const application = screen.getByRole('region', { name: 'Application' })
    // Ouverts en place, sous leur rubrique.
    expect(within(application).getByRole('link', { name: /^Paramètres/ })).toHaveAttribute('href', '/reglages?section=parametres')
    expect(within(application).getByRole('link', { name: /^Inscriptions/ })).toHaveAttribute('href', '/reglages?section=inscriptions')
    expect(within(application).getByText('Serveur Listmonk qui envoie les mails de l’application.')).toBeInTheDocument()
    // Sans audit:read, pas d'Historique ; les Licences sont ouvertes à tous.
    expect(within(application).queryByRole('link', { name: /^Historique/ })).not.toBeInTheDocument()
    // Une autre page : la tuile porte l'icône qui le dit.
    const licences = within(application).getByRole('link', { name: /^Licences/ })
    expect(licences).toHaveAttribute('href', '/licences')
    expect(within(licences).getByRole('img', { name: 'Ouvre une autre page' })).toBeInTheDocument()
    expect(within(application).getByRole('link', { name: /^Paramètres/ }).querySelector('[role="img"]')).toBeNull()
    const access = screen.getByRole('region', { name: 'Accès et identités' })
    expect(within(access).getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual(['/users', '/teams'])
  })

  it('une rubrique sans aucun élément permis n’apparaît pas ; les Licences restent', async () => {
    await i18n.changeLanguage('fr')
    setup([])
    expect(screen.queryByRole('region', { name: 'Accès et identités' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Connexions et intégrations' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /^Licences/ })).toBeInTheDocument()
  })
})
