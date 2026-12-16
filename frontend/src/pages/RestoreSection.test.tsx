import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { RestoreSection } from './RestoreSection'

// Restaurer une sauvegarde (ticket 2f779193). Exemple inventé : la sauvegarde d'une
// librairie en ligne.

const SUMMARY = {
  created_at: '2026-12-16T10:00:00+00:00',
  ossie_version: '0.9.0',
  schema_version: 139,
  instance_schema_version: 139,
  users: 2,
  spaces: 1,
  archive_bytes: 5 * 1024 * 1024,
  your_account_present: false,
  your_account_admin: false,
  public_url: 'https://librairie.example.com',
}

type Call = { path: string; init?: RequestInit }
let calls: Call[]
let statuses: object[]
let startAnswer: { status: number; body: object }

function json(body: object, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(body), { status }))
}

beforeEach(async () => {
  await i18n.changeLanguage('fr')
  calls = []
  statuses = []
  startAnswer = { status: 202, body: { id: 'jeton', state: 'running', step: 'database', done: 3, total: 10 } }
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string, init?: RequestInit) => {
      calls.push({ path, init })
      if (path === '/api/admin/restore/upload') return json({ id: 'jeton' }, 202)
      if (path === '/api/admin/restore/start') return json(startAnswer.body, startAnswer.status)
      if (path === '/api/admin/restore/status') return json(statuses.shift() ?? { state: 'none' })
      if (path === '/api/admin/restore') return Promise.resolve(new Response(null, { status: 204 }))
      return json({}, 404)
    }),
  )
})

afterEach(() => {
  vi.unstubAllGlobals()
})

async function upload() {
  const user = userEvent.setup()
  render(<RestoreSection />)
  const file = new File(['PK'], 'sauvegarde.zip', { type: 'application/zip' })
  await user.upload(screen.getByLabelText('Archive de sauvegarde (.zip)'), file)
  statuses.push({ state: 'none' }) // lecture au montage déjà faite ; la suivante suit le jeton
  await user.click(screen.getByRole('button', { name: 'Envoyer et contrôler l’archive' }))
  return { user, file }
}

describe('RestoreSection', () => {
  it('envoie l’archive en corps brut, puis montre le résumé et demande le mot de confirmation', async () => {
    statuses.push({ state: 'none' })
    const { user, file } = await upload()
    const sent = calls.find((c) => c.path === '/api/admin/restore/upload')
    expect(sent?.init?.method).toBe('POST')
    expect(sent?.init?.body).toBe(file)
    statuses.length = 0
    statuses.push({ id: 'jeton', state: 'ready', summary: SUMMARY })
    expect(await screen.findByText('https://librairie.example.com', {}, { timeout: 3000 })).toBeInTheDocument()
    const status = calls.filter((c) => c.path === '/api/admin/restore/status').at(-1)
    expect((status?.init?.headers as Record<string, string>)['X-Restore-Token']).toBe('jeton')
    expect(screen.getByText(/Votre compte n’est pas dans la sauvegarde/)).toBeInTheDocument()

    const restore = screen.getByRole('button', { name: 'Restaurer' })
    expect(restore).toBeDisabled()
    await user.type(screen.getByLabelText('Pour confirmer, tapez RESTAURER'), 'restaurer')
    expect(restore).toBeEnabled()
    statuses.push({ id: 'jeton', state: 'running', step: 'database', done: 3, total: 10 })
    await user.click(restore)
    const start = calls.find((c) => c.path === '/api/admin/restore/start')
    expect(JSON.parse(String(start?.init?.body))).toEqual({ token: 'jeton', confirmation: 'restaurer' })
    expect(await screen.findByText(/chargement de la base… \(3\/10\)/)).toBeInTheDocument()
  })

  it('dit ce qu’il faut revoir une fois la restauration finie', async () => {
    statuses.push({
      id: 'jeton',
      state: 'done',
      health_ok: true,
      review: {
        public_url: 'https://librairie.example.com',
        oidc_connectors: [{ label: 'Annuaire', issuer: 'https://annuaire.example.com' }],
        sources_cleared: true,
      },
    })
    render(<RestoreSection />)
    expect(await screen.findByText('Restauration terminée.')).toBeInTheDocument()
    expect(screen.getByText(/L’adresse publique restaurée : https:\/\/librairie\.example\.com/)).toBeInTheDocument()
    expect(screen.getByText('Annuaire — https://annuaire.example.com')).toBeInTheDocument()
    expect(screen.getByText(/relancez leurs collectes/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Se reconnecter' })).toBeInTheDocument()
  })

  it('montre la raison d’un refus, avec ses détails', async () => {
    statuses.push({ id: 'jeton', state: 'refused', error: { code: 'restore_other_master_key', args: {} } })
    render(<RestoreSection />)
    expect(await screen.findByText(/Archive refusée, rien n’a changé : Cette sauvegarde a été faite avec une autre clé maîtresse/)).toBeInTheDocument()
  })

  it('distingue un échec sans changement d’un échec après la bascule', async () => {
    statuses.push({ id: 'jeton', state: 'failed', changed: true, error: { code: 'restore_volumes_failed', args: {} } })
    render(<RestoreSection />)
    expect(await screen.findByText(/L’instance refuse de servir jusqu’à son prochain redémarrage/)).toBeInTheDocument()
  })

  it('abandonne une archive envoyée', async () => {
    statuses.push({ id: 'jeton', state: 'ready', summary: SUMMARY })
    const user = userEvent.setup()
    render(<RestoreSection />)
    await user.click(await screen.findByRole('button', { name: 'Abandonner cette archive' }))
    expect(calls.some((c) => c.path === '/api/admin/restore' && c.init?.method === 'DELETE')).toBe(true)
    await waitFor(() => expect(screen.getByLabelText('Archive de sauvegarde (.zip)')).toBeInTheDocument())
  })

  it('a ses libellés en anglais', async () => {
    await i18n.changeLanguage('en')
    statuses.push({ id: 'jeton', state: 'ready', summary: SUMMARY })
    render(<RestoreSection />)
    expect(await screen.findByLabelText('To confirm, type RESTORE')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Restore a backup' })).toBeInTheDocument()
  })
})
