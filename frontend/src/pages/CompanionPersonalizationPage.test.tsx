import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { App } from '../App'
import { CompanionPersonalizationPage } from './CompanionPersonalizationPage'
import { UnsavedProvider, hasUnsavedChanges } from '../referentiels/unsaved'

// Ticket 89ec7140 : page personnelle « Personnalisation du compagnon » — choisir son rôle,
// voir ses consignes en lecture seule, ajouter les siennes.

const ME = '/api/me/companion-personalization'

type Role = { id: string; label: string; description: string; instructions: string }
type Body = { role_id?: string | null; personal_instructions?: string }

const REDACTEUR: Role = {
  id: 'r1',
  label: 'Rédacteur',
  description: 'Écrit la documentation',
  instructions: '# Rédacteur\n\nTu écris de façon **concise**.',
}
const ANALYSTE: Role = { id: 'r2', label: 'Analyste', description: 'Analyse les modèles', instructions: 'Tu analyses.' }
const VIDE: Role = { id: 'r3', label: 'Vide', description: '', instructions: '' }

const INVITE =
  'Vous n’avez pas de rôle : choisissez-en un ci-dessous. Sans rôle, votre compagnon fonctionne quand même, sans consignes de rôle.'
const SAVED = /^Personnalisation enregistrée\. Elle s’appliquera à la prochaine session de votre compagnon\./

function json(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

type Server = { roles: Role[]; role_id: string | null; personal_instructions: string; max: number }

/** Un faux serveur qui tient la personnalisation de la personne connectée, comme le vrai :
 *  un champ absent n'est pas touché, un rôle absent du catalogue est refusé. */
function fakeServer(initial: Partial<Server> = {}) {
  const server: Server = { roles: [ANALYSTE, REDACTEUR], role_id: null, personal_instructions: '', max: 5000, ...initial }
  const calls: { path: string; method: string; body?: Body }[] = []
  const payload = () => ({
    role_id: server.role_id,
    personal_instructions: server.personal_instructions,
    roles: server.roles,
    limits: { personal_instructions: server.max },
  })
  const handle = (path: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    const body = init?.body ? (JSON.parse(String(init.body)) as Body) : undefined
    calls.push({ path, method, body })
    if (path !== ME) return undefined
    if (method === 'GET') return json(200, payload())
    if (body?.role_id && !server.roles.some((r) => r.id === body.role_id))
      return json(409, { error: 'companion_role_not_found', error_args: {} })
    const text = body?.personal_instructions?.trim()
    if (text !== undefined && text.length > server.max)
      return json(400, { error: 'invalid_request', error_args: { fields: ['companion_personal_instructions_too_long'] } })
    if (body && 'role_id' in body) server.role_id = body.role_id ?? null
    if (text !== undefined) server.personal_instructions = text
    return json(200, payload())
  }
  return { server, calls, handle }
}

function setup(initial: Partial<Server> = {}) {
  const fake = fakeServer(initial)
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => fake.handle(path, init) ?? json(200, {})),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <CompanionPersonalizationPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return fake
}

const writes = (calls: { path: string; method: string; body?: Body }[]) =>
  calls.filter((c) => c.path === ME && c.method !== 'GET').map((c) => c.body)

const roleInstructions = (label: string) => screen.getByLabelText(`Consignes du rôle « ${label} » (lecture seule)`)
const personal = () => screen.getByLabelText('Consignes personnelles')
const saveButton = () => screen.getByRole('button', { name: 'Enregistrer' })
// Les champs de texte des deux sections de ce ticket (les sections ajoutées depuis, comme
// les MCP supplémentaires du ticket e1c4c9ae, ont les leurs et leurs propres tests).
const textboxes = () =>
  ['Rôle', 'Mes consignes'].flatMap((name) => within(screen.getByRole('region', { name })).queryAllByRole('textbox'))

afterEach(() => vi.unstubAllGlobals())

describe('Personnalisation du compagnon', () => {
  it('sans rôle : la page invite à en choisir un ; choisir un rôle montre ses consignes en lecture seule', async () => {
    const { calls, server } = setup()
    const user = userEvent.setup()
    expect(await screen.findByText(INVITE)).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Aucun rôle/ })).toBeChecked()
    // Pour choisir : le libellé et la description courte de chaque rôle.
    expect(screen.getByRole('radio', { name: 'Analyste — Analyse les modèles' })).not.toBeChecked()
    expect(screen.getByRole('radio', { name: 'Rédacteur — Écrit la documentation' })).not.toBeChecked()
    expect(screen.queryByText(/Tu écris de façon/)).not.toBeInTheDocument()
    expect(saveButton()).toBeDisabled()

    await user.click(screen.getByRole('radio', { name: /^Rédacteur/ }))

    expect(roleInstructions('Rédacteur')).toHaveValue('# Rédacteur\n\nTu écris de façon **concise**.')
    expect(roleInstructions('Rédacteur')).toHaveAttribute('readonly')
    expect(screen.queryByText(INVITE)).not.toBeInTheDocument()
    // Rien n'est enregistré avant « Enregistrer ».
    expect(writes(calls)).toEqual([])

    await user.click(saveButton())

    expect(await screen.findByText(SAVED)).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('lancez une nouvelle conversation dans le volet du compagnon')
    expect(writes(calls)).toEqual([{ role_id: 'r1' }])
    expect(server.role_id).toBe('r1')
    expect(screen.getByRole('radio', { name: /^Rédacteur/ })).toBeChecked()
    expect(saveButton()).toBeDisabled()
  })

  it('changer de rôle conserve les consignes personnelles, enregistrées ou en cours de saisie', async () => {
    const { calls, server } = setup({ role_id: 'r1', personal_instructions: 'Tutoie-moi.' })
    const user = userEvent.setup()
    expect(await screen.findByRole('radio', { name: /^Rédacteur/ })).toBeChecked()
    expect(personal()).toHaveValue('Tutoie-moi.')

    await user.click(screen.getByRole('radio', { name: /^Analyste/ }))
    expect(roleInstructions('Analyste')).toHaveValue('Tu analyses.')
    expect(personal()).toHaveValue('Tutoie-moi.')
    await user.click(saveButton())
    await screen.findByText(SAVED)
    // Seul le rôle part : les consignes personnelles ne sont pas renvoyées, donc pas touchées.
    expect(writes(calls)).toEqual([{ role_id: 'r2' }])
    expect(server).toMatchObject({ role_id: 'r2', personal_instructions: 'Tutoie-moi.' })
    expect(personal()).toHaveValue('Tutoie-moi.')

    // Une saisie en cours survit aussi au changement de rôle.
    await user.type(personal(), ' Réponds en anglais.')
    await user.click(screen.getByRole('radio', { name: /^Rédacteur/ }))
    expect(roleInstructions('Rédacteur')).toHaveValue('# Rédacteur\n\nTu écris de façon **concise**.')
    expect(personal()).toHaveValue('Tutoie-moi. Réponds en anglais.')
    await user.click(saveButton())
    await screen.findByText(SAVED)
    expect(server).toMatchObject({ role_id: 'r1', personal_instructions: 'Tutoie-moi. Réponds en anglais.' })
  })

  it('on ajoute ses consignes sans toucher au rôle ; vides, elles sont acceptées', async () => {
    const { calls, server } = setup({ role_id: 'r1' })
    const user = userEvent.setup()
    await screen.findByRole('radio', { name: /^Rédacteur/ })
    expect(screen.getByText('0 / 5000 caractères')).toBeInTheDocument()

    await user.type(personal(), 'Réponds toujours en commençant par OK.')
    expect(screen.getByText('38 / 5000 caractères')).toBeInTheDocument()
    await user.click(saveButton())
    await screen.findByText(SAVED)
    expect(writes(calls)).toEqual([{ personal_instructions: 'Réponds toujours en commençant par OK.' }])

    await user.clear(personal())
    // Modifier après un enregistrement retire l'annonce : rien n'est encore enregistré.
    expect(screen.queryByText(SAVED)).not.toBeInTheDocument()
    await user.click(saveButton())
    await screen.findByText(SAVED)
    expect(writes(calls)[1]).toEqual({ personal_instructions: '' })
    expect(server).toMatchObject({ role_id: 'r1', personal_instructions: '' })
  })

  it('les consignes du rôle ne se modifient pas, et ne sont jamais rendues en HTML', async () => {
    const html = '<b>gras</b> <img src=x onerror="alert(1)"> <script>alert(1)</script>'
    const { calls } = setup({ roles: [{ ...REDACTEUR, instructions: html }], role_id: 'r1', personal_instructions: html })
    const user = userEvent.setup()
    const view = await waitFor(() => roleInstructions('Rédacteur'))
    expect(view).toHaveValue(html)
    expect(personal()).toHaveValue(html)
    for (const tag of ['b', 'img', 'script']) expect(document.body.querySelector(tag)).toBeNull()

    await user.type(view, 'Tu écris long.')
    expect(view).toHaveValue(html)
    expect(saveButton()).toBeDisabled()
    expect(writes(calls)).toEqual([])
    // Aucun autre champ ne porte un rôle : ni libellé, ni description, ni consignes à saisir.
    expect(textboxes()).toEqual([view, personal()])
  })

  it('rôle sans consignes : dit simplement', async () => {
    setup({ roles: [VIDE], role_id: 'r3' })
    expect(await screen.findByText('Le rôle « Vide » n’a pas de consignes.')).toBeInTheDocument()
    expect(textboxes()).toEqual([personal()])
  })

  it('rôle supprimé par l’administrateur : la page invite à en choisir un, les consignes personnelles restent', async () => {
    // Ce que le serveur rend après la suppression : plus de rôle, les consignes gardées.
    setup({ roles: [ANALYSTE], role_id: null, personal_instructions: 'Tutoie-moi.' })
    expect(await screen.findByText(INVITE)).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Aucun rôle/ })).toBeChecked()
    expect(screen.queryByRole('radio', { name: /^Rédacteur/ })).not.toBeInTheDocument()
    expect(personal()).toHaveValue('Tutoie-moi.')
  })

  it('on peut revenir à aucun rôle', async () => {
    const { calls, server } = setup({ role_id: 'r1', personal_instructions: 'Tutoie-moi.' })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: /^Aucun rôle/ }))
    expect(screen.getByText(INVITE)).toBeInTheDocument()
    await user.click(saveButton())
    await screen.findByText(SAVED)
    expect(writes(calls)).toEqual([{ role_id: null }])
    expect(server).toMatchObject({ role_id: null, personal_instructions: 'Tutoie-moi.' })
  })

  it('catalogue vide : la page le dit, et on écrit quand même ses consignes', async () => {
    const { calls } = setup({ roles: [] })
    const user = userEvent.setup()
    expect(
      await screen.findByText('Aucun rôle n’est proposé pour l’instant. Votre compagnon fonctionne sans consignes de rôle.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('radio')).not.toBeInTheDocument()
    expect(screen.queryByText(INVITE)).not.toBeInTheDocument()
    await user.type(personal(), 'Tutoie-moi.')
    await user.click(saveButton())
    await screen.findByText(SAVED)
    expect(writes(calls)).toEqual([{ personal_instructions: 'Tutoie-moi.' }])
  })

  it('consignes trop longues : message clair, enregistrement impossible, rien n’est envoyé ni tronqué', async () => {
    const { calls } = setup({ max: 20 })
    const user = userEvent.setup()
    await screen.findByText('0 / 20 caractères')
    await user.type(personal(), 'x'.repeat(21))
    expect(screen.getByRole('alert')).toHaveTextContent('Consignes trop longues : 20 caractères au plus.')
    expect(personal()).toHaveValue('x'.repeat(21))
    expect(personal()).toBeInvalid()
    expect(saveButton()).toBeDisabled()
    expect(writes(calls)).toEqual([])

    // Revenu sous la borne, on enregistre.
    await user.type(personal(), '{Backspace}')
    expect(screen.getByText('20 / 20 caractères')).toBeInTheDocument()
    await user.click(saveButton())
    await screen.findByText(SAVED)
    expect(writes(calls)).toEqual([{ personal_instructions: 'x'.repeat(20) }])
  })

  it('refus du serveur pour des consignes trop longues : message traduit, saisie gardée', async () => {
    const { server } = setup()
    const user = userEvent.setup()
    await screen.findByText('0 / 5000 caractères')
    await user.type(personal(), 'Tutoie-moi.')
    // La borne du serveur fait foi (elle a pu changer depuis l'ouverture de la page).
    server.max = 5
    await user.click(saveButton())
    expect(await screen.findByText('Vos consignes dépassent la limite de 5 000 caractères.')).toBeInTheDocument()
    expect(personal()).toHaveValue('Tutoie-moi.')
    expect(screen.queryByText(SAVED)).not.toBeInTheDocument()
    expect(server.personal_instructions).toBe('')
  })

  it('rôle supprimé pendant que la page était ouverte : refus traduit, catalogue relu, saisie gardée', async () => {
    const { calls, server } = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: /^Rédacteur/ }))
    await user.type(personal(), 'Tutoie-moi.')
    server.roles = [ANALYSTE]

    await user.click(saveButton())

    expect(await screen.findByText('Ce rôle n’existe plus.')).toBeInTheDocument()
    expect(server).toMatchObject({ role_id: null, personal_instructions: '' })
    // Le rôle disparu n'est plus proposé ; la page invite à en choisir un autre.
    await waitFor(() => expect(screen.queryByRole('radio', { name: /^Rédacteur/ })).not.toBeInTheDocument())
    expect(screen.getByText(INVITE)).toBeInTheDocument()
    expect(personal()).toHaveValue('Tutoie-moi.')

    await user.click(saveButton())
    await screen.findByText(SAVED)
    expect(writes(calls)).toEqual([
      { role_id: 'r1', personal_instructions: 'Tutoie-moi.' },
      { personal_instructions: 'Tutoie-moi.' },
    ])
    expect(server).toMatchObject({ role_id: null, personal_instructions: 'Tutoie-moi.' })
  })

  it('les sections de la page, et aucune section vide ni « à venir »', async () => {
    setup()
    await screen.findByText(INVITE)
    // « Skills » : ticket e79a0079 (SkillsSection.test.tsx) ; « MCP supplémentaires » :
    // ticket e1c4c9ae (McpSection.test.tsx).
    expect(screen.getAllByRole('region').map((r) => r.getAttribute('aria-label'))).toEqual([
      'Rôle',
      'Mes consignes',
      'Skills',
      'MCP supplémentaires',
    ])
    expect(screen.queryByText(/à venir|bientôt/i)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Mes connexions agents' })).toHaveAttribute('href', '/agent-connections')
  })

  it('aucun appel ne désigne un compte : la page lit et écrit la sienne', async () => {
    const { calls } = setup()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: /^Analyste/ }))
    await user.click(saveButton())
    await screen.findByText(SAVED)
    // La page et ses sections « Skills » (ticket e79a0079) et « MCP supplémentaires »
    // (ticket e1c4c9ae), « Mes clés de modèles » (ticket cbcd24b2) : toujours « les
    // miennes », jamais celles d'un autre compte.
    expect([...new Set(calls.map((c) => c.path))].sort()).toEqual(
      [ME, '/api/me/companion-keys', '/api/me/companion-mcp', '/api/me/companion-skill-proposals'].sort(),
    )
    expect(writes(calls).every((body) => Object.keys(body ?? {}).every((k) => !/user|email/.test(k)))).toBe(true)
  })

  it('lecture impossible : l’erreur est dite, aucun formulaire', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => json(500, { error: 'internal_error', error_args: {} })),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <CompanionPersonalizationPage />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
  })
})

// Cause D de l'epic « Ne jamais perdre une saisie » (ticket 3ec1604d) : au retour d'un
// enregistrement réussi, seules les modifications envoyées sont retirées.
describe('Saisie pendant l’enregistrement', () => {
  /** Le faux serveur, dont les écritures attendent `release()` pour répondre. */
  function setupHeld(initial: Partial<Server> = {}, refuse = false) {
    const fake = fakeServer(initial)
    let release: () => void = () => {}
    let held = 0
    vi.stubGlobal(
      'fetch',
      vi.fn((path: string, init?: RequestInit) => {
        if (path === ME && init?.method && init.method !== 'GET') {
          held += 1
          return new Promise<Response>((resolve) => {
            release = () =>
              void (refuse
                ? json(409, { error: 'companion_role_not_found', error_args: {} })
                : fake.handle(path, init)!
              ).then(resolve)
          })
        }
        return fake.handle(path, init) ?? json(200, {})
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter>
          <UnsavedProvider>
            <CompanionPersonalizationPage />
          </UnsavedProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return { ...fake, held: () => held, release: () => release() }
  }

  it('les consignes tapées pendant l’envoi du rôle restent, signalées non enregistrées', async () => {
    const { calls, server, held, release } = setupHeld({ role_id: 'r1', personal_instructions: 'Tutoie-moi.' })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: /^Analyste/ }))
    await user.click(saveButton())
    await waitFor(() => expect(held()).toBe(1))

    await user.type(personal(), ' Réponds en français.')
    release()

    await waitFor(() => expect(server.role_id).toBe('r2'))
    expect(writes(calls)).toEqual([{ role_id: 'r2' }])
    await waitFor(() => expect(saveButton()).toHaveTextContent('Enregistrer'))
    expect(screen.getByRole('radio', { name: /^Analyste/ })).toBeChecked()
    expect(personal()).toHaveValue('Tutoie-moi. Réponds en français.')
    expect(saveButton()).toBeEnabled()
    expect(hasUnsavedChanges()).toBe(true)

    // Le second envoi ne porte que les consignes : le rôle est déjà enregistré.
    await user.click(saveButton())
    await waitFor(() => expect(held()).toBe(2))
    release()
    await screen.findByText(SAVED)
    expect(writes(calls)[1]).toEqual({ personal_instructions: 'Tutoie-moi. Réponds en français.' })
    expect(hasUnsavedChanges()).toBe(false)
  })

  it('sans frappe pendant l’envoi : la valeur enregistrée est montrée, rien n’est signalé', async () => {
    const { held, release } = setupHeld({ role_id: 'r1', personal_instructions: 'Tutoie-moi.' })
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Consignes personnelles'), ' Sois bref.')
    await user.click(saveButton())
    await waitFor(() => expect(held()).toBe(1))
    release()
    await screen.findByText(SAVED)
    expect(personal()).toHaveValue('Tutoie-moi. Sois bref.')
    expect(saveButton()).toBeDisabled()
    expect(hasUnsavedChanges()).toBe(false)
  })

  it('envoi refusé : toute la saisie reste', async () => {
    const { held, release } = setupHeld({ role_id: 'r1', personal_instructions: 'Tutoie-moi.' }, true)
    const user = userEvent.setup()
    await user.click(await screen.findByRole('radio', { name: /^Analyste/ }))
    await user.click(saveButton())
    await waitFor(() => expect(held()).toBe(1))
    await user.type(personal(), ' Sois bref.')
    release()
    expect(await screen.findByText('Ce rôle n’existe plus.')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Analyste/ })).toBeChecked()
    expect(personal()).toHaveValue('Tutoie-moi. Sois bref.')
    expect(hasUnsavedChanges()).toBe(true)
  })
})

describe('Accès à la page', () => {
  function renderApp({ authenticated = true, accepted = true, path = '/companion-personalization' } = {}) {
    const fake = fakeServer({ role_id: 'r1' })
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) => {
        if (url === '/api/session')
          return json(200, {
            bootstrap_required: false,
            authenticated,
            // Aucune capacité : la page est personnelle, elle n'en demande pas.
            user: authenticated ? { email: 'ana@example.org', role: 'user' } : null,
            capabilities: [],
          })
        if (url === '/api/companions')
          return json(200, accepted ? [{ id: 'github-copilot', label: 'GitHub Copilot', linked: false, max_chars: 20000 }] : [])
        return fake.handle(url, init) ?? Promise.resolve(new Response('', { status: 200 }))
      }),
    )
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={[path]}>
          <App />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    return fake
  }

  it('connecté, sans aucune capacité : la page s’ouvre sur sa propre personnalisation', async () => {
    renderApp()
    expect(await screen.findByRole('heading', { level: 1, name: 'Personnalisation du compagnon' })).toBeInTheDocument()
    expect(await screen.findByRole('radio', { name: /^Rédacteur/ })).toBeChecked()
  })

  it('sans session : renvoyé à la connexion, rien n’est lu', async () => {
    const { calls } = renderApp({ authenticated: false })
    // L'écran de connexion, pas la page.
    expect(await screen.findByLabelText('Adresse email')).toBeInTheDocument()
    expect(screen.queryByText('Personnalisation du compagnon')).not.toBeInTheDocument()
    expect(calls.filter((c) => c.path === ME)).toEqual([])
  })

  it('le menu de l’utilisateur y mène, à côté de « Mes connexions agents »', async () => {
    renderApp({ path: '/agent-connections' })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /ana@example\.org/ }))
    const menu = screen.getByRole('menu')
    const items = within(menu)
      .getAllByRole('menuitem')
      .map((item) => item.textContent)
    // En tête du menu depuis le retrait de « Accueil » (Gael, 11/12/2026 : l'accueil passe par la marque).
    expect(items.slice(0, 2)).toEqual(['Mes connexions agents', 'Personnalisation du compagnon'])
    await user.click(within(menu).getByRole('menuitem', { name: 'Personnalisation du compagnon' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Personnalisation du compagnon' })).toBeInTheDocument()
  })

  it('sans compagnon accepté : le menu ne la propose pas', async () => {
    renderApp({ accepted: false, path: '/agent-connections' })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: /ana@example\.org/ }))
    const menu = screen.getByRole('menu')
    expect(within(menu).getByRole('menuitem', { name: 'Mes connexions agents' })).toBeInTheDocument()
    expect(within(menu).queryByRole('menuitem', { name: 'Personnalisation du compagnon' })).not.toBeInTheDocument()
  })
})
