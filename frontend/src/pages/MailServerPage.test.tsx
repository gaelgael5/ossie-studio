import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import '../i18n'
import { MailServerPage } from './MailServerPage'
import { previewDocument } from './MailTemplates'

// Ticket 97b00ec2 : la page « Serveur de mail (Listmonk) ».

const SERVER: { secrets: { slug: string; label: string }[]; [k: string]: unknown } = {
  enabled: false,
  url: '',
  secret_slug: null,
  from_email: '',
  from_name: '',
  secrets: [{ slug: 'listmonk', label: 'Listmonk prod' }],
  templates: { expected: 10, synced: [] },
}

// Les modèles de messages (modèles de messages : aperçu) : la liste et un modèle simulés.
const SYNCED_AT = '2026-12-04T12:00:00+00:00'
const PREVIEW_HTML =
  '<!doctype html>\n<html><body style="background:#f1f5f7"><p>Bonjour Camille Exemple,</p>' +
  '<script>window.parent.document.title = "détourné"</script>' +
  '<a href="https://ossie.example/lien-d-exemple">Confirmer mon adresse</a></body></html>\n'
const SOURCE_HTML =
  '<!doctype html>\n<html><body style="background:#f1f5f7"><p>Bonjour {{ .Tx.Data.nom }},</p>' +
  '<a href="{{ .Tx.Data.lien }}">Confirmer mon adresse</a></body></html>\n'

function templateList(allSynced: boolean) {
  const synced = { state: 'synced', synced_at: SYNCED_AT }
  return {
    messages: [
      { message: 'test', templates: [{ language: 'fr', ...synced }, { language: 'en', ...synced }] },
      {
        message: 'confirmation-inscription',
        templates: [
          { language: 'fr', ...synced },
          allSynced ? { language: 'en', ...synced } : { language: 'en', state: 'missing', synced_at: null },
        ],
      },
      // Un message et une culture que l'écran ne sait pas encore nommer.
      { message: 'message-a-venir', templates: [{ language: 'de', ...synced }] },
    ],
  }
}

function templateDetail(path: string, allSynced: boolean) {
  const [message, language] = path.replace('/api/mail/templates/', '').split('/')
  const pending = !allSynced && message === 'confirmation-inscription' && language === 'en'
  return {
    message,
    language,
    name: `ossie-${message}-${language}`,
    subject: 'Confirmez votre adresse pour créer votre compte Ossie Studio',
    body: SOURCE_HTML,
    state: pending ? 'missing' : 'synced',
    synced_at: pending ? null : SYNCED_AT,
    preview: { subject: 'Confirmez votre adresse pour créer votre compte Ossie Studio', html: PREVIEW_HTML },
  }
}

function setup(
  capabilities: string[] = ['settings:read', 'settings:write', 'secrets:write'],
  saved: Record<string, unknown> = {},
  // Gestes refusés par le serveur, « MÉTHODE chemin » ; la liste peut changer en cours de test.
  failing: string[] = [],
  // Enregistrer et tester le serveur : administrateur seulement.
  admin = true,
) {
  const calls: { path: string; method: string; body?: unknown }[] = []
  const server = () => ({ ...SERVER, ...saved })
  let allSynced = false
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
      if (failing.includes(`${method} ${path}`)) {
        const refused = { error: 'mail_listmonk_refused', http_status: 401, reason: 'jeton refusé' }
        return Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve(JSON.stringify(refused)) })
      }
      let body: unknown = {}
      if (path === '/api/session') body = { user: { email: 'a@b.c', capabilities }, capabilities, is_admin: admin }
      else if (path === '/api/mail/server') {
        // Le réglage enregistré est rangé : la relecture qui suit le rend (ticket a4bc300a).
        if (method === 'PUT') Object.assign(saved, JSON.parse(String(init!.body)))
        body = server()
      }
      else if (path === '/api/mail/server/test') body = { ok: true }
      else if (path === '/api/mail/templates/sync') {
        allSynced = true
        body = { ...server(), created: 1, updated: 3 }
      } else if (path === '/api/mail/templates') body = templateList(allSynced)
      else if (path.startsWith('/api/mail/templates/')) body = templateDetail(path, allSynced)
      else if (path === '/api/secrets' && method === 'POST') {
        SERVER.secrets = [...SERVER.secrets, { slug: 'listmonk-prod', label: 'Listmonk prod 2' }]
        body = { slug: 'listmonk-prod' }
      }
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify(body)) })
    }),
  )
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <MailServerPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return calls
}

afterEach(() => vi.unstubAllGlobals())

describe('Serveur de mail', () => {
  it('l’identifiant se choisit parmi les secrets Listmonk ; on teste puis on enregistre le réglage saisi', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://listmonk.exemple.fr')
    await user.selectOptions(screen.getByLabelText('Identifiant d’API'), 'listmonk')
    await user.type(screen.getByLabelText('Adresse de l’expéditeur'), 'no-reply@exemple.fr')
    await user.click(screen.getByRole('checkbox', { name: 'Activé' }))
    await user.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByText('Connexion acceptée par Listmonk.')).toBeInTheDocument()
    expect(calls.find((c) => c.path === '/api/mail/server/test')?.body).toMatchObject({
      url: 'https://listmonk.exemple.fr',
      secret_slug: 'listmonk',
    })
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
    expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({
      enabled: true,
      url: 'https://listmonk.exemple.fr',
      secret_slug: 'listmonk',
      from_email: 'no-reply@exemple.fr',
      from_name: '',
    })
    expect(screen.getByText('0 modèle(s) synchronisé(s) sur 10')).toBeInTheDocument()
  })
})

// Ticket 3e90f679 : l'erreur affichée est celle du dernier geste lancé.
describe('Serveur de mail — un geste en échec ne masque pas la réussite du suivant', () => {
  const fill = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://listmonk.exemple.fr')
    await user.selectOptions(screen.getByLabelText('Identifiant d’API'), 'listmonk')
  }

  it('« Tester » en échec puis « Enregistrer » réussi : l’erreur du test disparaît, « Réglage enregistré » s’affiche', async () => {
    setup(undefined, {}, ['POST /api/mail/server/test'])
    const user = userEvent.setup()
    await fill(user)
    await user.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Réglage enregistré.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('« Enregistrer » en échec puis « Tester » réussi : seule la réussite du test s’affiche', async () => {
    setup(undefined, {}, ['PUT /api/mail/server'])
    const user = userEvent.setup()
    await fill(user)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByText('Connexion acceptée par Listmonk.')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('un geste en échec affiche son erreur sans le message de réussite d’avant', async () => {
    const failing: string[] = []
    setup(undefined, {}, failing)
    const user = userEvent.setup()
    await fill(user)
    await user.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByText('Connexion acceptée par Listmonk.')).toBeInTheDocument()
    failing.push('PUT /api/mail/server')
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText('Connexion acceptée par Listmonk.')).toBeNull()
  })

  it('création d’un secret réussie après un test en échec : ni l’erreur ni un ancien message ne restent', async () => {
    const failing: string[] = []
    setup(undefined, {}, failing)
    const user = userEvent.setup()
    await fill(user)
    await user.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText('Réglage enregistré.')).toBeInTheDocument()
    failing.push('POST /api/mail/server/test')
    await user.click(screen.getByRole('button', { name: 'Tester la connexion' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Nouveau secret' }))
    await user.type(screen.getByLabelText('Libellé'), 'Listmonk prod')
    await user.type(screen.getByLabelText('Utilisateur d’API'), 'ossie-api')
    await user.type(screen.getByLabelText('Jeton'), 'le-jeton')
    await user.click(screen.getByRole('button', { name: 'Créer et sélectionner' }))
    await waitFor(() => expect(screen.getByLabelText('Identifiant d’API')).toHaveValue('listmonk-prod'))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByText('Réglage enregistré.')).toBeNull()
  })
})

describe('Serveur de mail — « + » à droite du secret', () => {
  it('crée le secret Listmonk sur place et le choisit, sans perdre la saisie', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Adresse de Listmonk'), 'https://listmonk.exemple.fr')
    await user.click(screen.getByRole('button', { name: 'Nouveau secret' }))
    await user.type(screen.getByLabelText('Libellé'), 'Listmonk prod')
    await user.type(screen.getByLabelText('Utilisateur d’API'), 'ossie-api')
    await user.type(screen.getByLabelText('Jeton'), 'le-jeton')
    await user.click(screen.getByRole('button', { name: 'Créer et sélectionner' }))
    await waitFor(() => expect(screen.getByLabelText('Identifiant d’API')).toHaveValue('listmonk-prod'))
    expect(screen.getByLabelText('Adresse de Listmonk')).toHaveValue('https://listmonk.exemple.fr')
    expect(calls.find((c) => c.path === '/api/secrets')?.body).toEqual({
      slug: 'listmonk-prod',
      label: 'Listmonk prod',
      category: 'listmonk',
      username: 'ossie-api',
      value: 'le-jeton',
    })
  })
})

// Gael : « voir les templates que je synchronise », choisis dans une liste déroulante où
// les cultures sont en retrait sous chaque message ; le modèle final, et un onglet technique.
describe('Serveur de mail — consulter les modèles de messages', () => {
  const choose = async (user: ReturnType<typeof userEvent.setup>, value: string) => {
    const list = await screen.findByLabelText('Voir un modèle')
    await waitFor(() => expect(within(list).getAllByRole('group')).toHaveLength(3))
    await user.selectOptions(list, value)
  }

  it('la liste range les cultures sous chaque message, nommés en clair, avec leur état', async () => {
    setup()
    const list = await screen.findByLabelText('Voir un modèle')
    const confirmation = await within(list).findByRole('group', { name: 'Confirmation d’inscription' })
    // Un message que l'écran ne sait pas nommer garde son nom technique, sa culture aussi.
    expect(within(list).getAllByRole('group').map((g) => g.getAttribute('label'))).toEqual([
      'Mail de test',
      'Confirmation d’inscription',
      'message-a-venir',
    ])
    expect(within(list).getByRole('option', { name: 'de' })).toHaveValue('message-a-venir/de')
    // Sous le message, ses cultures ; celle qui n'est pas dans Listmonk le dit.
    expect(within(confirmation).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Français',
      'Anglais (à synchroniser)',
    ])
    // Rien n'est choisi à l'ouverture : ni aperçu ni onglets.
    expect(list).toHaveValue('')
    expect(screen.queryByRole('tablist')).not.toBeInTheDocument()
  })

  it('une culture choisie montre le mail rendu avec les valeurs d’exemple, dans un cadre isolé', async () => {
    const calls = setup()
    const user = userEvent.setup()
    await choose(user, 'confirmation-inscription/fr')
    const frame = await screen.findByTitle('Aperçu du mail')
    expect(calls.some((c) => c.path === '/api/mail/templates/confirmation-inscription/fr' && c.method === 'GET')).toBe(true)
    // La liste fermée ne montre que la culture : le titre nomme le message.
    expect(screen.getByRole('heading', { name: 'Confirmation d’inscription — Français' })).toBeInTheDocument()
    expect(screen.getByRole('tab', { name: 'Aperçu' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel', { name: 'Aperçu' })).toContainElement(frame)
    expect(screen.getByText('Confirmez votre adresse pour créer votre compte Ossie Studio')).toBeInTheDocument()
    // Le mail est celui que le serveur a rendu, valeurs d'exemple comprises.
    expect(frame.getAttribute('srcdoc')).toContain('<p>Bonjour Camille Exemple,</p>')
    expect(frame.getAttribute('srcdoc')).toContain('href="https://ossie.example/lien-d-exemple"')
    expect(screen.getByText(/^Synchronisé le /)).toBeInTheDocument()
  })

  it('rien du mail ne s’exécute ni ne sort du cadre', async () => {
    setup()
    const user = userEvent.setup()
    await choose(user, 'confirmation-inscription/fr')
    const frame = await screen.findByTitle('Aperçu du mail')
    // `sandbox` vide : aucune permission (ni script, ni formulaire, ni fenêtre, ni accès
    // à l'application) ; le mail n'est jamais versé dans la page elle-même.
    expect(frame.tagName).toBe('IFRAME')
    expect(frame.getAttribute('sandbox')).toBe('')
    expect(frame).not.toHaveAttribute('src')
    expect(document.querySelector('script')).toBeNull()
    expect(screen.queryByText(/Bonjour Camille Exemple/)).not.toBeInTheDocument()
    // Les liens d'exemple visent une nouvelle fenêtre, que le cadre interdit.
    expect(previewDocument('<p>mail</p>')).toBe('<base target="_blank"><p>mail</p>')
    expect(frame.getAttribute('srcdoc')).toMatch(/^<base target="_blank">/)
  })

  it('l’onglet « Technique » montre le nom dans Listmonk, le sujet et la source avec ses variables', async () => {
    setup()
    const user = userEvent.setup()
    await choose(user, 'confirmation-inscription/fr')
    await user.click(await screen.findByRole('tab', { name: 'Technique' }))
    expect(screen.getByRole('tab', { name: 'Technique' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: 'Aperçu' })).toHaveAttribute('aria-selected', 'false')
    const panel = screen.getByRole('tabpanel', { name: 'Technique' })
    expect(within(panel).getByText('ossie-confirmation-inscription-fr')).toBeInTheDocument()
    expect(within(panel).getByText('Confirmez votre adresse pour créer votre compte Ossie Studio')).toBeInTheDocument()
    // La source est montrée comme du texte : les variables y sont, rien n'est rendu.
    const source = within(panel).getByLabelText('Source du modèle')
    expect(source.textContent).toBe(SOURCE_HTML)
    expect(source.querySelector('p')).toBeNull()
    expect(screen.queryByTitle('Aperçu du mail')).not.toBeInTheDocument()
  })

  it('un modèle absent de Listmonk le dit ; après une synchronisation, il est à jour', async () => {
    const calls = setup(undefined, { url: 'https://listmonk.exemple.fr', secret_slug: 'listmonk' })
    const user = userEvent.setup()
    await choose(user, 'confirmation-inscription/en')
    expect(await screen.findByText('Pas encore synchronisé')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Synchroniser les modèles' }))
    expect(await screen.findByText(/^Synchronisé le /)).toBeInTheDocument()
    expect(screen.queryByText('Pas encore synchronisé')).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('option', { name: 'Anglais', selected: true })).toBeInTheDocument())
    expect(calls.some((c) => c.path === '/api/mail/templates/sync' && c.method === 'POST')).toBe(true)
  })

  it('avec le seul droit de lecture, les modèles se consultent et rien ne se modifie', async () => {
    const calls = setup(['settings:read'], {}, [], false)
    const user = userEvent.setup()
    await choose(user, 'test/fr')
    expect(await screen.findByTitle('Aperçu du mail')).toBeInTheDocument()
    await user.click(screen.getByRole('tab', { name: 'Technique' }))
    expect(screen.getByText('ossie-test-fr')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Synchroniser les modèles' })).not.toBeInTheDocument()
    // Aucun champ de saisie dans le modèle : il se lit, il ne s'écrit pas.
    const panel = screen.getByRole('tabpanel', { name: 'Technique' })
    expect(within(panel).queryByRole('textbox')).not.toBeInTheDocument()
    expect(within(panel).queryByRole('button')).not.toBeInTheDocument()
    expect(calls.every((c) => c.method === 'GET')).toBe(true)
  })
})

// Les mails de réinitialisation, avec leur jeton, partent par le serveur enregistré : un
// compte de réglages qui y mettait le sien prenait le compte de l'administrateur.
describe('Serveur de mail — enregistrer et tester réservés à l’administrateur', () => {
  it('avec settings:write sans être administrateur : la connexion se lit, la page dit pourquoi, modèles et mail de test restent', async () => {
    const calls = setup(['settings:read', 'settings:write', 'secrets:write'], { enabled: true, url: 'https://listmonk.exemple.fr', secret_slug: 'listmonk' }, [], false)
    expect(await screen.findByLabelText('Adresse de Listmonk')).toBeDisabled()
    expect(screen.getByLabelText('Identifiant d’API')).toBeDisabled()
    expect(screen.getByText(/Seul un administrateur enregistre et teste le serveur de mail/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Tester la connexion' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Enregistrer' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Nouveau secret' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Synchroniser les modèles' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Envoyer un mail de test' })).toBeInTheDocument()
    expect(calls.some((c) => c.path === '/api/mail/server' && c.method === 'PUT')).toBe(false)
  })
})
