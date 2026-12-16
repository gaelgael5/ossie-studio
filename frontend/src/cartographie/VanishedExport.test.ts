import { describe, expect, it } from 'vitest'
import type { TFunction } from 'i18next'
import { loadForImageExport } from './VanishedItems'
import type { ArchimateElement } from './urbanArchimate'

// Les exports d'image d'un modèle montrent les disparus comme l'éditeur : nommés « ⚠ … »
// et en rouge (Gael, 15/12/2026). Modèle inventé de librairie.

const t = ((key: string, opts?: { key?: string }) =>
  `${key === 'cartoMovedName' ? 'Incohérent' : 'Disparu'} : ${opts?.key}`) as unknown as TFunction

function fakeElement() {
  const calls: string[] = []
  const loaded: Record<string, unknown>[] = []
  const errors: string[][] = []
  const styles: Record<string, unknown>[] = []
  const element = {
    loadModel: (model: Record<string, unknown>) => {
      calls.push('load')
      loaded.push(model)
      return Promise.resolve({ warnings: [] })
    },
    setObjectsInError: (keys: string[]) => {
      calls.push('errors')
      errors.push(keys)
    },
    setRelationStyles: (table: Record<string, unknown>) => {
      calls.push('styles')
      styles.push(table)
    },
  } as unknown as ArchimateElement
  return { element, calls, loaded, errors, styles }
}

const doc = (cle: string, nom: string) => ({ chemin: `objets/${cle}.yaml`, data: { cle, nom } })

describe("Export d'image d'un modèle : disparus nommés et en rouge", () => {
  it('passe les clés en erreur avant le chargement, et le modèle avec les noms « ⚠ … » sans `disparus`', async () => {
    const { element, calls, loaded, errors } = fakeElement()
    await loadForImageExport(
      element,
      {
        documents: [doc('APP-LIB', 'Librairie'), doc('FLX-VENTE', 'Vente'), doc('FLX-STOCK', 'Stock')],
        disparus: [
          { cle: 'FLX-VENTE', type: 'flux', relation: true, cause: 'absent' },
          { cle: 'FLX-STOCK', type: 'flux', relation: true, cause: 'bouts' },
        ],
      },
      {},
      t,
    )
    expect(calls).toEqual(['styles', 'errors', 'load'])
    expect(errors).toEqual([['FLX-VENTE', 'FLX-STOCK']])
    expect(loaded[0].disparus).toBeUndefined()
    const names = (loaded[0].documents as { data: { nom: string } }[]).map((d) => d.data.nom)
    expect(names).toEqual(['Librairie', 'Disparu : FLX-VENTE', 'Incohérent : FLX-STOCK'])
  })

  it('sans disparu : aucun appel à setObjectsInError, modèle inchangé', async () => {
    const { element, calls, loaded } = fakeElement()
    const model = { documents: [doc('APP-LIB', 'Librairie')] }
    await loadForImageExport(element, model, {}, t)
    expect(calls).toEqual(['styles', 'load'])
    expect(loaded[0]).toBe(model)
  })

  // Ticket 1b3f33e3 : l'image montre le trait que l'éditeur dessine.
  it('donne le style du trait des relations par type avant le chargement, jamais dans le modèle', async () => {
    const { element, calls, loaded, styles } = fakeElement()
    const model = { documents: [doc('FLX-VENTE', 'Vente')] }
    await loadForImageExport(element, model, { flux: { motif: 'plein', epaisseur: 2 } }, t)
    expect(calls).toEqual(['styles', 'load'])
    expect(styles).toEqual([{ flux: { motif: 'plein', epaisseur: 2 } }])
    expect(loaded[0]).toBe(model)
  })

  it('composant sans `setRelationStyles` : l’export se fait quand même (critère 7)', async () => {
    const loaded: unknown[] = []
    const bare = { loadModel: (m: unknown) => (loaded.push(m), Promise.resolve({ warnings: [] })) } as unknown as ArchimateElement
    await loadForImageExport(bare, { documents: [] }, { flux: { motif: 'plein' } }, t)
    expect(loaded).toHaveLength(1)
  })
})
