import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { ForgotPasswordPage, ResetPasswordPage, SignupConfirmPage, SignupPage } from './AccountPages'

// Epic Inscription : créer un compte (e932a493), mot de passe oublié (cdd479c6).

type Call = { path: string; body?: Record<string, unknown> }

function setup(path: string, replies: Record<string, unknown> = {}) {
  const calls: Call[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      calls.push({ path: url, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      const body = url in replies ? replies[url] : url === '/api/auth/signup-options' ? { inscription: true, mot_de_passe_oublie: true } : { ok: true }
      const status = (body as { error?: string })?.error ? 400 : 200
      return Promise.resolve({ ok: status < 400, status, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/inscription" element={<SignupPage />} />
          <Route path="/inscription/confirmer" element={<SignupConfirmPage />} />
          <Route path="/mot-de-passe/oublie" element={<ForgotPasswordPage />} />
          <Route path="/mot-de-passe/nouveau" element={<ResetPasswordPage />} />
          <Route path="/" element={<p>Accueil</p>} />
          <Route path="/login" element={<p>Page de connexion</p>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Créer un compte', () => {
  it('nom, adresse, mot de passe confirmé ; puis « un mail de confirmation a été envoyé »', async () => {
    const calls = setup('/inscription')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse email'), 'marie@exemple.fr')
    await user.type(screen.getByLabelText('Nom'), 'Marie')
    await user.type(screen.getByLabelText('Mot de passe'), 'un-mot-de-passe-solide')
    await user.type(screen.getByLabelText('Confirmer le mot de passe'), 'un-mot-de-passe-solidX')
    expect(screen.getByText('Les deux mots de passe ne sont pas identiques.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Créer mon compte' })).toBeDisabled()
    await user.clear(screen.getByLabelText('Confirmer le mot de passe'))
    await user.type(screen.getByLabelText('Confirmer le mot de passe'), 'un-mot-de-passe-solide')
    await user.click(screen.getByRole('button', { name: 'Créer mon compte' }))
    expect(await screen.findByText('Un mail de confirmation a été envoyé à marie@exemple.fr.')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/api/auth/signup')?.body).toMatchObject({
      email: 'marie@exemple.fr',
      display_name: 'Marie',
      password: 'un-mot-de-passe-solide',
    })
  })

  it('inscriptions non proposées : la page le dit', async () => {
    setup('/inscription', { '/api/auth/signup-options': { inscription: false, mot_de_passe_oublie: false } })
    expect(await screen.findByText('Cette fonction n’est pas proposée pour l’instant.')).toBeInTheDocument()
  })

  it('le lien de confirmation crée le compte une seule fois et mène à l’accueil', async () => {
    const calls = setup('/inscription/confirmer?jeton=abc')
    // Rien ne part à l'ouverture (filtres de messagerie, 07/12/2026) : seulement au clic.
    const button = await screen.findByRole('button', { name: 'Confirmer mon adresse' })
    expect(calls.filter((c) => c.path === '/api/auth/signup/confirm')).toEqual([])
    await userEvent.setup().click(button)
    expect(await screen.findByText('Accueil')).toBeInTheDocument()
    expect(calls.filter((c) => c.path === '/api/auth/signup/confirm')).toEqual([
      { path: '/api/auth/signup/confirm', body: { token: 'abc' } },
    ])
  })

  it('lien de confirmation déjà utilisé : se connecter, ou recommencer', async () => {
    setup('/inscription/confirmer?jeton=abc', { '/api/auth/signup/confirm': { error: 'signup_token_invalid' } })
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Confirmer mon adresse' }))
    expect(await screen.findByText(/Ce lien n’est plus valable/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Se connecter' })).toHaveAttribute('href', '/login')
    expect(screen.getByRole('link', { name: 'Recommencer l’inscription' })).toHaveAttribute('href', '/inscription')
  })
})

describe('Mot de passe oublié', () => {
  it('la réponse est toujours la même', async () => {
    const calls = setup('/mot-de-passe/oublie?email=lea%40exemple.fr')
    const user = userEvent.setup()
    expect(await screen.findByLabelText('Adresse email')).toHaveValue('lea@exemple.fr')
    await user.click(screen.getByRole('button', { name: 'Envoyer le lien' }))
    expect(await screen.findByText('Si un compte existe pour cette adresse, un mail vient d’être envoyé.')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/api/auth/password/forgot')?.body).toEqual({ email: 'lea@exemple.fr' })
  })

  it('nouveau mot de passe : enregistré, retour à la connexion', async () => {
    const calls = setup('/mot-de-passe/nouveau?jeton=xyz', { '/api/auth/password/check': { valid: true } })
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Mot de passe'), 'nouveau-mot-de-passe')
    await user.type(screen.getByLabelText('Confirmer le mot de passe'), 'nouveau-mot-de-passe')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Enregistrer le mot de passe' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: 'Enregistrer le mot de passe' }))
    expect(await screen.findByText('Page de connexion')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/api/auth/password/reset')?.body).toEqual({ token: 'xyz', password: 'nouveau-mot-de-passe' })
  })

  it('lien expiré : message et nouvelle demande', async () => {
    setup('/mot-de-passe/nouveau?jeton=xyz', { '/api/auth/password/check': { valid: false } })
    expect(await screen.findByText(/Ce lien n’est plus valable/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Demander un nouveau lien' })).toHaveAttribute('href', '/mot-de-passe/oublie')
  })
})
