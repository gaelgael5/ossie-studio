import { describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { Link, RouterProvider, createMemoryRouter, useLocation, useNavigate } from 'react-router'
import { UnsavedProvider, useDirty, useSaveShortcut, useSwitchGuard, useUnsaved } from './unsaved'

// Bug 5a6b0213 : demander s'il faut enregistrer avant de quitter l'écran.

function Editor({ save, shortcut = 'model' }: { save: () => Promise<unknown>; shortcut?: string }) {
  const [dirty, setDirty] = useState(false)
  useUnsaved('model', { label: 'Modèle', dirty, saveable: true }, save)
  useSaveShortcut(() => shortcut)
  const marked = useDirty('model').length > 0
  return (
    <>
      <button type="button" onClick={() => setDirty(true)}>
        modifier
      </button>
      {marked ? <span>pastille</span> : null}
      <Link to="/ailleurs">partir</Link>
    </>
  )
}

// Bug 62a8c315 : un écran qui crée puis navigue tout de suite (la fiche créée)
// ne doit pas déclencher la garde — elle relançait la création.
function Creator({ save }: { save: () => Promise<unknown> }) {
  const [dirty, setDirty] = useState(false)
  const navigate = useNavigate()
  const release = useUnsaved('nouveau', { label: 'Nouvel objet', dirty, saveable: true }, save)
  return (
    <>
      <button type="button" onClick={() => setDirty(true)}>
        saisir
      </button>
      <button
        type="button"
        onClick={async () => {
          await save()
          release()
          navigate('/ailleurs')
        }}
      >
        créer
      </button>
    </>
  )
}

function setup(save: () => Promise<unknown> = () => Promise.resolve(), shortcut = 'model') {
  const router = createMemoryRouter(
    [
      {
        path: '/ecran',
        element: (
          <UnsavedProvider>
            <Editor save={save} shortcut={shortcut} />
          </UnsavedProvider>
        ),
      },
      { path: '/ailleurs', element: <p>ailleurs</p> },
    ],
    { initialEntries: ['/ecran'] },
  )
  render(<RouterProvider router={router} />)
  return router
}

describe('garde de sortie (bug 5a6b0213)', () => {
  it('sans modification : on part sans question', async () => {
    const user = userEvent.setup()
    setup()
    await user.click(screen.getByRole('link', { name: 'partir' }))
    expect(screen.getByText('ailleurs')).toBeInTheDocument()
  })

  it('avec modification : Rester, puis Quitter sans enregistrer', async () => {
    const user = userEvent.setup()
    const save = vi.fn(() => Promise.resolve())
    setup(save)
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    expect(screen.getByText('pastille')).toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'partir' }))
    expect(screen.getByRole('dialog', { name: 'Modifications non enregistrées' })).toBeInTheDocument()
    expect(screen.getByText('Modèle')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.queryByText('ailleurs')).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'partir' }))
    await user.click(screen.getByRole('button', { name: 'Quitter sans enregistrer' }))
    expect(await screen.findByText('ailleurs')).toBeInTheDocument()
    expect(save).not.toHaveBeenCalled()
  })

  it('Enregistrer et quitter : enregistre puis part ; un refus fait rester', async () => {
    const user = userEvent.setup()
    const save = vi.fn().mockRejectedValueOnce(new Error('refus')).mockResolvedValueOnce(undefined)
    setup(save)
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('link', { name: 'partir' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(save).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('ailleurs')).not.toBeInTheDocument()
    await user.click(screen.getByRole('link', { name: 'partir' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(await screen.findByText('ailleurs')).toBeInTheDocument()
    expect(save).toHaveBeenCalledTimes(2)
  })
})

describe('Cmd+S / Ctrl+S (ticket 718f28e5)', () => {
  const press = (init: KeyboardEventInit) => {
    const event = new KeyboardEvent('keydown', { key: 's', bubbles: true, cancelable: true, ...init })
    window.dispatchEvent(event)
    return event
  }

  it('enregistre l’onglet affiché quand il est modifié, et bloque le navigateur', async () => {
    const user = userEvent.setup()
    const save = vi.fn(() => Promise.resolve())
    setup(save)
    // Sans modification : intercepté, rien d'enregistré.
    expect(press({ ctrlKey: true }).defaultPrevented).toBe(true)
    expect(save).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    press({ ctrlKey: true })
    // Le premier enregistrement revient avant le second appui (ticket 1d534d68).
    await act(async () => undefined)
    press({ metaKey: true })
    expect(save).toHaveBeenCalledTimes(2)
    // Une autre touche n'est pas interceptée.
    expect(press({ key: 'a', ctrlKey: true }).defaultPrevented).toBe(false)
  })

  // Ticket 1d534d68 : le raccourci se comporte comme le bouton « Enregistrer », protégé
  // contre le double clic. Deux enregistrements concurrents du même contenu faisaient
  // refuser le second (relation déjà créée) et afficher son erreur après un succès.
  it('deux Ctrl+S rapprochés : un seul enregistrement tant que le premier n’est pas revenu (1d534d68, critères 1 et 4)', async () => {
    const user = userEvent.setup()
    let finish = () => undefined as void
    const save = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)))
    setup(save)
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    press({ ctrlKey: true })
    // Toujours intercepté pendant l'enregistrement : jamais « Enregistrer sous ».
    expect(press({ ctrlKey: true }).defaultPrevented).toBe(true)
    expect(press({ metaKey: true }).defaultPrevented).toBe(true)
    expect(save).toHaveBeenCalledTimes(1)
    await act(async () => finish())
  })

  it('touche tenue (répétition du clavier) : aucun enregistrement de plus (1d534d68, critère 2)', async () => {
    const user = userEvent.setup()
    const save = vi.fn(() => Promise.resolve())
    setup(save)
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    press({ ctrlKey: true })
    await act(async () => undefined)
    expect(press({ ctrlKey: true, repeat: true }).defaultPrevented).toBe(true)
    expect(save).toHaveBeenCalledTimes(1)
  })

  it('après le retour du premier (succès ou échec), un nouveau Ctrl+S relance l’enregistrement (1d534d68, critère 3)', async () => {
    const user = userEvent.setup()
    const save = vi
      .fn<() => Promise<unknown>>()
      .mockImplementationOnce(() => Promise.reject(new Error('refusé')))
      .mockImplementation(() => Promise.resolve())
    setup(save)
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    press({ ctrlKey: true })
    await act(async () => undefined)
    press({ ctrlKey: true })
    await act(async () => undefined)
    press({ ctrlKey: true })
    expect(save).toHaveBeenCalledTimes(3)
  })

  it('n’enregistre pas un onglet qui n’est pas affiché', async () => {
    const user = userEvent.setup()
    const save = vi.fn(() => Promise.resolve())
    setup(save, 'values')
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    press({ ctrlKey: true })
    expect(save).not.toHaveBeenCalled()
  })

  it('créer puis naviguer aussitôt : pas de garde, une seule création (bug 62a8c315)', async () => {
    const user = userEvent.setup()
    const save = vi.fn(() => Promise.resolve())
    const router = createMemoryRouter(
      [
        {
          path: '/ecran',
          element: (
            <UnsavedProvider>
              <Creator save={save} />
            </UnsavedProvider>
          ),
        },
        { path: '/ailleurs', element: <p>ailleurs</p> },
      ],
      { initialEntries: ['/ecran'] },
    )
    render(<RouterProvider router={router} />)
    await user.click(screen.getByRole('button', { name: 'saisir' }))
    await user.click(screen.getByRole('button', { name: 'créer' }))
    expect(await screen.findByText('ailleurs')).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(save).toHaveBeenCalledTimes(1)
  })
})

// Ticket 0820f4ac : un écran qui porte l'objet en cours d'édition dans un paramètre de
// l'adresse (le document ouvert de la Documentation) le déclare ; changer ce paramètre,
// même sur le même chemin, c'est quitter. Les autres paramètres, et les écrans qui ne
// déclarent rien, ne retiennent pas.
function ParamEditor({ leaveParams }: { leaveParams?: string[] }) {
  const [dirty, setDirty] = useState(false)
  useUnsaved('doc', { label: 'Document', dirty, saveable: true, leaveParams }, () => Promise.resolve())
  const { guard, dialog } = useSwitchGuard()
  const navigate = useNavigate()
  const location = useLocation()
  return (
    <>
      <button type="button" onClick={() => setDirty(true)}>
        modifier
      </button>
      <Link to="/ecran?doc=b">autre document</Link>
      <Link to="/ecran?doc=a&q=x">filtrer</Link>
      <Link to="/ailleurs">partir</Link>
      <button type="button" onClick={() => guard([''], () => navigate('/ecran?doc=b'))}>
        ouvrir b
      </button>
      <button type="button" onClick={() => guard([''], () => undefined)}>
        ouvrir une fenêtre
      </button>
      {dialog}
      <output aria-label="adresse">{location.pathname + location.search}</output>
    </>
  )
}

function setupParams(leaveParams?: string[]) {
  const router = createMemoryRouter(
    [
      {
        path: '/ecran',
        element: (
          <UnsavedProvider>
            <ParamEditor leaveParams={leaveParams} />
          </UnsavedProvider>
        ),
      },
      { path: '/ailleurs', element: <p>ailleurs</p> },
    ],
    { initialEntries: ['/ecran?doc=a'] },
  )
  render(<RouterProvider router={router} />)
  return router
}

const address = () => screen.getByRole('status', { name: 'adresse' }).textContent

describe('garde de sortie : paramètres de l’adresse déclarés (ticket 0820f4ac)', () => {
  it('le paramètre déclaré change : la question est posée, avec les mots d’un changement dans l’écran', async () => {
    const user = userEvent.setup()
    setupParams(['doc'])
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('link', { name: 'autre document' }))
    const dialog = screen.getByRole('dialog', { name: 'Modifications non enregistrées' })
    expect(dialog).toHaveTextContent('ce que tu ouvres s’appuie sur la version enregistrée')
    await user.click(screen.getByRole('button', { name: 'Rester' }))
    expect(address()).toBe('/ecran?doc=a')
    await user.click(screen.getByRole('link', { name: 'autre document' }))
    await user.click(screen.getByRole('button', { name: 'Continuer sans enregistrer' }))
    expect(address()).toBe('/ecran?doc=b')
  })

  it('un autre paramètre change (filtre, recherche) : pas de question', async () => {
    const user = userEvent.setup()
    setupParams(['doc'])
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('link', { name: 'filtrer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(address()).toBe('/ecran?doc=a&q=x')
  })

  it('sans déclaration (Référentiels, Définitions…) : un paramètre qui change ne retient pas ; le chemin, toujours', async () => {
    const user = userEvent.setup()
    setupParams()
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('link', { name: 'autre document' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(address()).toBe('/ecran?doc=b')
    await user.click(screen.getByRole('link', { name: 'partir' }))
    expect(screen.getByRole('dialog')).toHaveTextContent('Les enregistrer avant de quitter ?')
    expect(screen.getByRole('button', { name: 'Quitter sans enregistrer' })).toBeInTheDocument()
  })

  it('déjà demandé par la fenêtre d’un changement dans l’écran : la navigation qui suit ne repose pas la question', async () => {
    const user = userEvent.setup()
    setupParams(['doc'])
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('button', { name: 'ouvrir b' }))
    await user.click(screen.getByRole('button', { name: 'Continuer sans enregistrer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(address()).toBe('/ecran?doc=b')
  })

  it('ce laissez-passer ne dure que la réponse : la navigation d’après est de nouveau retenue', async () => {
    const user = userEvent.setup()
    setupParams(['doc'])
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('button', { name: 'ouvrir une fenêtre' }))
    await user.click(screen.getByRole('button', { name: 'Continuer sans enregistrer' }))
    // Rien n'a été abandonné (pas de `discard`) : l'onglet est toujours modifié.
    await user.click(screen.getByRole('link', { name: 'autre document' }))
    expect(screen.getByRole('dialog', { name: 'Modifications non enregistrées' })).toBeInTheDocument()
    expect(address()).toBe('/ecran?doc=a')
  })
})

// Ticket G8 (epic 0dcc66bc) : un enregistrement lancé par le bouton de la page, puis Ctrl+S
// (ou « Enregistrer et quitter ») pendant l'envoi, partait une seconde fois en parallèle.
// La page déclare son envoi en cours (`saving`) ; le registre suit ceux qu'il lance.
function PageWithButton({ send }: { send: () => Promise<unknown> }) {
  const [dirty, setDirty] = useState(false)
  const [pending, setPending] = useState(false)
  const save = async () => {
    setPending(true)
    try {
      await send()
      setDirty(false)
    } finally {
      setPending(false)
    }
  }
  useUnsaved('model', { label: 'Modèle', dirty, saveable: true, saving: pending }, save)
  useSaveShortcut(() => 'model')
  return (
    <>
      <button type="button" onClick={() => setDirty(true)}>
        modifier
      </button>
      <button type="button" disabled={pending} onClick={() => void save().catch(() => undefined)}>
        bouton de la page
      </button>
      <Link to="/ailleurs">partir</Link>
    </>
  )
}

describe('un enregistrement à la fois, quel que soit le geste (ticket G8)', () => {
  const press = () => window.dispatchEvent(new KeyboardEvent('keydown', { key: 's', ctrlKey: true, bubbles: true, cancelable: true }))

  function setupPage() {
    const sends: (() => void)[] = []
    const fails: ((e: Error) => void)[] = []
    const send = vi.fn(
      () =>
        new Promise<void>((resolve, reject) => {
          sends.push(resolve)
          fails.push(reject)
        }),
    )
    const router = createMemoryRouter(
      [
        {
          path: '/ecran',
          element: (
            <UnsavedProvider>
              <PageWithButton send={send} />
            </UnsavedProvider>
          ),
        },
        { path: '/ailleurs', element: <p>ailleurs</p> },
      ],
      { initialEntries: ['/ecran'] },
    )
    render(<RouterProvider router={router} />)
    return { send, finish: () => act(async () => sends.at(-1)?.()), fail: () => act(async () => fails.at(-1)?.(new Error('refus'))) }
  }

  it('bouton de la page, puis Ctrl+S pendant l’envoi : un seul envoi', async () => {
    const user = userEvent.setup()
    const { send, finish } = setupPage()
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('button', { name: 'bouton de la page' }))
    press()
    expect(send).toHaveBeenCalledTimes(1)
    await finish()
  })

  it('après le retour du bouton, en échec comme en succès, Ctrl+S relance un envoi', async () => {
    const user = userEvent.setup()
    const { send, fail, finish } = setupPage()
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('button', { name: 'bouton de la page' }))
    await fail()
    press()
    expect(send).toHaveBeenCalledTimes(2)
    await finish()
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    press()
    expect(send).toHaveBeenCalledTimes(3)
    await finish()
  })

  it('« Enregistrer et quitter » pendant l’envoi du bouton : attend cet envoi, n’en lance pas un second, puis part', async () => {
    const user = userEvent.setup()
    const { send, finish } = setupPage()
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    await user.click(screen.getByRole('button', { name: 'bouton de la page' }))
    await user.click(screen.getByRole('link', { name: 'partir' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(send).toHaveBeenCalledTimes(1)
    await finish()
    expect(await screen.findByText('ailleurs')).toBeInTheDocument()
    expect(send).toHaveBeenCalledTimes(1)
  })

  it('« Enregistrer et quitter » pendant un envoi lancé par Ctrl+S : un seul envoi', async () => {
    const user = userEvent.setup()
    const { send, finish } = setupPage()
    await user.click(screen.getByRole('button', { name: 'modifier' }))
    press()
    await user.click(screen.getByRole('link', { name: 'partir' }))
    await user.click(screen.getByRole('button', { name: 'Enregistrer et quitter' }))
    expect(send).toHaveBeenCalledTimes(1)
    await finish()
    expect(await screen.findByText('ailleurs')).toBeInTheDocument()
    expect(send).toHaveBeenCalledTimes(1)
  })
})

