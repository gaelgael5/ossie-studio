import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import i18n from '../i18n'
import { ApiRequestError } from '../errors'
import { RestoreLostDialog, restoreLostPaths } from './RestoreLostDialog'

// Décision de Gael (ticket 35c565de) : confirmation des fichiers créés perdus au retour à
// une version.

describe('restoreLostPaths', () => {
  it('rend la liste du refus `version_restore_created_lost`', () => {
    const err = new ApiRequestError({ error: 'version_restore_created_lost', error_args: { created_lost: ['a.yaml', 'b.yaml'] } }, 409)
    expect(restoreLostPaths(err)).toEqual(['a.yaml', 'b.yaml'])
  })

  it('autre refus, ou erreur qui n’est pas de l’API : null', () => {
    expect(restoreLostPaths(new ApiRequestError({ error: 'version_not_found' }, 404))).toBeNull()
    expect(restoreLostPaths(new Error('réseau'))).toBeNull()
    expect(restoreLostPaths(new ApiRequestError({ error: 'version_restore_created_lost', error_args: {} }, 409))).toBeNull()
  })
})

describe('RestoreLostDialog', () => {
  it('au-delà de 30 fichiers, un nombre pour le reste', async () => {
    await i18n.changeLanguage('fr')
    const paths = Array.from({ length: 32 }, (_, i) => `domaines/f${String(i).padStart(2, '0')}.yaml`)
    render(<RestoreLostDialog number={3} paths={paths} busy={false} onConfirm={() => {}} onCancel={() => {}} />)
    const list = screen.getByRole('list', { name: 'Fichiers créés qui seront perdus' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(31)
    expect(list).toHaveTextContent('domaines/f29.yaml')
    expect(list).not.toHaveTextContent('domaines/f30.yaml')
    expect(list).toHaveTextContent('et 2 autres')
    expect(screen.getByRole('button', { name: 'Revenir et perdre 32 fichiers' })).toBeEnabled()
  })

  it('un seul fichier : le singulier', async () => {
    await i18n.changeLanguage('fr')
    render(<RestoreLostDialog number={1} paths={['a.yaml']} busy={false} onConfirm={() => {}} onCancel={() => {}} />)
    expect(screen.getByRole('alert')).toHaveTextContent('1 fichier créé dans votre brouillon sera perdu définitivement.')
    expect(screen.getByRole('button', { name: 'Revenir et perdre 1 fichier' })).toBeInTheDocument()
  })
})
