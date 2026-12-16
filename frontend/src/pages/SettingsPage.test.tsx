import { cleanup, render, screen, within } from '@testing-library/react'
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
    // Historique et Licences ne sont pas des réglages (bloc « À propos » du menu).
    expect(screen.queryByRole('link', { name: /^Historique/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /^Licences/ })).not.toBeInTheDocument()
    expect(within(application).getByRole('link', { name: /^Paramètres/ }).querySelector('[role="img"]')).toBeNull()
    const access = screen.getByRole('region', { name: 'Accès et identités' })
    expect(within(access).getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual(['/users', '/teams'])
    // Une autre page : la tuile porte l'icône qui le dit.
    const users = within(access).getByRole('link', { name: /^Utilisateurs/ })
    expect(within(users).getByRole('img', { name: 'Ouvre une autre page' })).toBeInTheDocument()
  })

  it('la vignette « Définitions » (ticket 9e8b6b9c) : ouverte en place, pour qui lit le glossaire seulement', async () => {
    await i18n.changeLanguage('fr')
    setup(['definitions:read'])
    const application = screen.getByRole('region', { name: 'Application' })
    expect(within(application).getByRole('link', { name: /^Définitions/ })).toHaveAttribute('href', '/reglages?section=definitions')
    cleanup()
    setup(['cartographie:write'])
    expect(screen.queryByRole('link', { name: /^Définitions/ })).not.toBeInTheDocument()
  })

  it('la vignette « Sauvegarde » (ticket 4bd30611) : pour qui tient backup:admin seulement', async () => {
    await i18n.changeLanguage('fr')
    setup(['backup:admin'])
    const application = screen.getByRole('region', { name: 'Application' })
    expect(within(application).getByRole('link', { name: /^Sauvegarde/ })).toHaveAttribute('href', '/reglages?section=sauvegarde')
    cleanup()
    setup(['settings:read', 'settings:write'])
    expect(screen.queryByRole('link', { name: /^Sauvegarde/ })).not.toBeInTheDocument()
  })

  it('une rubrique sans aucun élément permis n’apparaît pas ; sans aucun droit, la page le dit', async () => {
    await i18n.changeLanguage('fr')
    setup([])
    expect(screen.queryByRole('region', { name: 'Application' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Accès et identités' })).not.toBeInTheDocument()
    expect(screen.getByText('Aucun réglage ne vous est ouvert.')).toBeInTheDocument()
  })
})
