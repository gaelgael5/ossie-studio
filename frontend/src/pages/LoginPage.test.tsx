import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { LoginPage } from './LoginPage'

/** Page atteinte après la connexion : affiche l'adresse où le routeur a mené. */
function Landing() {
  const location = useLocation()
  return <p data-testid="landing">{location.pathname + location.search}</p>
}

const ACME = { id: 'c1', label: 'Acme', prompt: 'Continuez avec Acme' }

function setup(analyze: unknown, initial = '/login', signupOptions = { inscription: false, mot_de_passe_oublie: false }) {
  const calls: { path: string; body: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      // Les options d'inscription (epic Inscription) ne comptent pas parmi les appels
      // de la connexion que ces tests surveillent.
      if (path === '/api/auth/signup-options') {
        return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(signupOptions)) })
      }
      calls.push({ path, body: String(init?.body ?? '') })
      const body = path === '/api/auth/login/analyze' ? analyze : { user: {} }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  const assign = vi.fn()
  vi.stubGlobal('location', { ...window.location, assign })
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[initial]}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="*" element={<Landing />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { calls, assign }
}

async function typeEmail(email: string) {
  const user = userEvent.setup()
  await user.type(screen.getByLabelText('Adresse email'), email)
  await user.click(screen.getByRole('button', { name: 'Continuer' }))
  return user
}

afterEach(() => vi.unstubAllGlobals())

describe('LoginPage — connexion en deux temps (ticket 145b1414)', () => {
  it("n'affiche d'abord que l'email et la flèche", () => {
    setup({ next: 'password', connectors: [] })
    expect(screen.getByLabelText('Adresse email')).toBeInTheDocument()
    expect(screen.queryByLabelText('Mot de passe')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Continuer' })).toHaveClass('login-arrow')
  })

  it("refuse un email mal formé sans appeler le serveur", async () => {
    const { calls } = setup({ next: 'password', connectors: [] })
    await typeEmail('pas-un-email')
    expect(screen.getByText('Saisissez une adresse email valide.')).toBeInTheDocument()
    expect(calls).toHaveLength(0)
  })

  it('domaine inconnu : bascule sur le mot de passe puis se connecte', async () => {
    const { calls } = setup({ next: 'password', connectors: [] })
    const user = await typeEmail('jean@ailleurs.org')
    const password = await screen.findByLabelText('Mot de passe')
    expect(calls[0].body).toBe(JSON.stringify({ email: 'jean@ailleurs.org' }))
    expect(screen.queryByText('Continuez avec Acme')).not.toBeInTheDocument()
    await user.type(password, 'mot-de-passe-solide')
    await user.click(screen.getByRole('button', { name: 'Se connecter' }))
    await waitFor(() => expect(calls.some((c) => c.path === '/api/login')).toBe(true))
  })

  it('domaine connu sans mot de passe : part vers le fournisseur avec login_hint et next', async () => {
    const { assign } = setup({ next: 'oidc', connectors: [ACME] }, '/login?next=%2Fsources')
    await typeEmail('jean@example.com')
    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(
        '/auth/oidc/c1/login?login_hint=jean%40example.com&next=%2Fsources',
      ),
    )
  })

  it('domaine connu avec mot de passe : formulaire puis phrases des connecteurs', async () => {
    setup({ next: 'password_oidc', connectors: [ACME, { id: 'c2', label: 'Autre', prompt: '' }] })
    await typeEmail('admin@example.com')
    expect(await screen.findByLabelText('Mot de passe')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Continuez avec Acme' })).toHaveAttribute(
      'href',
      '/auth/oidc/c1/login?login_hint=admin%40example.com',
    )
    // Sans phrase saisie : la formule par défaut.
    expect(screen.getByRole('link', { name: 'Se connecter avec Autre' })).toBeInTheDocument()
  })

  it("plusieurs connecteurs pour le domaine : on choisit, on peut changer d'email", async () => {
    setup({ next: 'oidc', connectors: [ACME, { id: 'c2', label: 'Autre', prompt: '' }] })
    const user = await typeEmail('jean@example.com')
    expect(await screen.findByRole('link', { name: 'Continuez avec Acme' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Mot de passe')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: "Changer d'email" }))
    expect(await screen.findByLabelText('Adresse email')).toHaveValue('jean@example.com')
  })

  it('domaine sans connecteur : sous le mot de passe, les connecteurs sans domaine (ticket 4cdd787d)', async () => {
    const GOOGLE = { id: 'c3', label: 'Google', prompt: '' }
    const { assign } = setup({ next: 'password', connectors: [GOOGLE] })
    await typeEmail('jean@ailleurs.org')
    expect(await screen.findByLabelText('Mot de passe')).toBeInTheDocument()
    // Pas de redirection : la personne choisit.
    expect(assign).not.toHaveBeenCalled()
    expect(screen.getByRole('link', { name: 'Se connecter avec Google' })).toHaveAttribute(
      'href',
      '/auth/oidc/c3/login?login_hint=jean%40ailleurs.org',
    )
  })

  it('le premier écran ne montre aucune liste de fournisseurs', () => {
    setup({ next: 'password', connectors: [] })
    expect(screen.queryByRole('link', { name: /Se connecter avec/ })).not.toBeInTheDocument()
  })

  it('après le travelling, le second écran ne refait pas de fondu', async () => {
    setup({ next: 'password', connectors: [] })
    await typeEmail('jean@ailleurs.org')
    const card = (await screen.findByLabelText('Mot de passe')).closest('main')!
    expect(card).toHaveClass('login-entering')
    // L'écran de l'email sort, puis est retiré (fin du travelling, 1,8 s).
    await waitFor(() => expect(document.querySelector('.login-leaving')).toBeNull(), { timeout: 3000 })
    expect(card).toHaveClass('login-entering')
    expect(card).not.toHaveClass('login-fade')
  })

  it("affiche l'erreur rapportée par le retour OIDC", () => {
    setup({ next: 'password', connectors: [] }, '/login?error=oidc_email_unverified')
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })
})

describe('LoginPage — liens de l’epic Inscription', () => {
  it('« Créer un compte » et « Mot de passe oublié ? » ne paraissent que s’ils sont proposés', async () => {
    setup({ next: 'password', connectors: [] }, '/login', { inscription: true, mot_de_passe_oublie: true })
    expect(await screen.findByRole('link', { name: 'Créer un compte' })).toHaveAttribute('href', '/inscription')
    await typeEmail('lea@exemple.fr')
    expect(await screen.findByRole('link', { name: 'Mot de passe oublié ?' })).toHaveAttribute(
      'href',
      '/mot-de-passe/oublie?email=lea%40exemple.fr',
    )
  })

  it('rien de proposé : aucun des deux liens', async () => {
    setup({ next: 'password', connectors: [] })
    await typeEmail('lea@exemple.fr')
    await screen.findByLabelText('Mot de passe')
    expect(screen.queryByRole('link', { name: 'Mot de passe oublié ?' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Créer un compte' })).not.toBeInTheDocument()
  })
})

describe('LoginPage — retour après la connexion (?next=)', () => {
  async function loginWithPassword(initial: string) {
    setup({ next: 'password', connectors: [] }, initial)
    const user = await typeEmail('jean@example.com')
    await user.type(await screen.findByLabelText('Mot de passe'), 'mot-de-passe-solide')
    await user.click(screen.getByRole('button', { name: 'Se connecter' }))
    return (await screen.findByTestId('landing')).textContent
  }

  it("ramène à l'adresse locale demandée", async () => {
    expect(await loginWithPassword('/login?next=%2Fsources%3Fq%3Dx')).toBe('/sources?q=x')
  })

  it.each(['//example.com/piege', 'https://example.com/piege', '/\\example.com'])(
    "une adresse vers un autre site (%s) ramène à l'accueil",
    async (target) => {
      expect(await loginWithPassword(`/login?next=${encodeURIComponent(target)}`)).toBe('/')
    },
  )
})
