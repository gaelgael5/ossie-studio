import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import '../i18n'
import { TrigramField } from './TrigramField'
import type { TrigramHolder } from './trigram'

// Champ « Trigramme » (ticket 77a0c330) : facultatif, forme vérifiée à la saisie, doublon
// nommé (type, clé, nom), refus du serveur affiché sous le champ.

const objects: TrigramHolder[] = [
  { ref: 'application/APP-MDM', key: 'APP-MDM', name: 'Référentiel MDM', type_title: 'Application', trigram: 'MDM' },
]

function Harness({
  problems = [],
  initial = '',
  ownRef = null,
}: {
  problems?: { code: string; field: string; detail?: string }[]
  initial?: string
  ownRef?: string | null
}) {
  const [value, setValue] = useState(initial)
  return (
    <TrigramField
      id="t"
      value={value}
      onChange={setValue}
      readOnly={false}
      objects={objects}
      ownRef={ownRef}
      problems={problems}
      saved={initial}
    />
  )
}

afterEach(cleanup)

describe('TrigramField', () => {
  it('ne signale rien quand il est vide', () => {
    render(<Harness />)
    expect(screen.getByRole('textbox', { name: 'Trigramme' })).toHaveValue('')
    expect(screen.queryByText(/trois lettres A-Z/)).toBeNull()
  })

  it('dit la forme attendue pour une saisie mal formée', async () => {
    render(<Harness />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Trigramme' }), 'm1m')
    expect(screen.getByText('Exactement trois lettres A-Z (ex. MDM), sans chiffre ni accent.')).toBeInTheDocument()
  })

  it('nomme l’objet qui porte déjà le trigramme saisi en minuscules', async () => {
    render(<Harness />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Trigramme' }), 'mdm')
    expect(screen.getByText('Trigramme déjà porté par Application APP-MDM (Référentiel MDM).')).toBeInTheDocument()
  })

  it('ne refuse pas un doublon déjà là tant que l’objet garde son trigramme', async () => {
    // Deux brouillons publiés chacun de leur côté : signalé par la validation, mais l'objet
    // qui le porte se modifie encore (le serveur ne refuse qu'un trigramme changé).
    render(<Harness initial="MDM" ownRef="processus/PRC-ACHAT" />)
    expect(screen.queryByText(/déjà porté/)).toBeNull()
    const field = screen.getByRole('textbox', { name: 'Trigramme' })
    await userEvent.clear(field)
    await userEvent.type(field, 'mdm')
    expect(screen.queryByText(/déjà porté/)).toBeNull()
  })

  it('affiche sous le champ le refus du serveur qui le concerne', () => {
    render(<Harness problems={[{ code: 'object_trigram_taken', field: '_key', detail: 'Processus PRC-A (Achat)' }]} />)
    expect(screen.getByText('trigramme déjà porté par Processus PRC-A (Achat)')).toBeInTheDocument()
  })
})
