import { describe, expect, it } from 'vitest'
import { NOTHING, mergeRows, serverRows, settled, withApplied, withRemoved } from './pendingValues'

// Les modifications en attente de l'onglet Valeurs, hors écran (ticket 24b501cf) : l'identité
// des valeurs et la fusion avec la liste du serveur. L'onglet lui-même est éprouvé dans
// `ValuesTab.test.tsx`.

const KEY = ['code']
const BE = { code: 'BE', libelle: 'Belgique' }
const FR = { code: 'FR', libelle: 'France' }
const AT = { code: 'AT', libelle: 'Autriche' }
const uids = (values: Record<string, unknown>[], key: string[] = KEY) => serverRows(values, undefined, key).map((r) => r.uid)
const newUid = () => 'n1'

describe('pendingValues — identité des valeurs du serveur', () => {
  it('avec une clé, l’identité ne dépend ni du rang ni du reste de la valeur', () => {
    const [be, fr] = uids([BE, FR])
    expect(uids([AT, { ...FR, libelle: 'Frankreich' }, BE]).slice(1)).toEqual([fr, be])
  })

  it('sans clé, l’identité est le contenu, quel que soit l’ordre des propriétés', () => {
    const [first] = uids([{ a: 1, b: { x: 1, y: 2 } }], [])
    expect(uids([{ z: 0 }, { b: { y: 2, x: 1 }, a: 1 }], [])[1]).toBe(first)
    expect(uids([{ a: 1, b: { x: 1, y: 3 } }], [])[0]).not.toBe(first)
  })

  it('deux valeurs de même clé, ou identiques sans clé, gardent chacune la sienne', () => {
    expect(new Set(uids([BE, { ...BE, libelle: 'doublon' }])).size).toBe(2)
    expect(new Set(uids([{ a: 1 }, { a: 1 }], [])).size).toBe(2)
  })

  it('une clé incomplète ne se confond pas avec une clé vide de texte', () => {
    expect(uids([{ libelle: 'sans code' }])[0]).not.toBe(uids([{ code: '' }])[0])
  })

  it('les conditions d’affichage, rendues par rang, suivent leur valeur', () => {
    const hidden = { cachees: ['libelle'], erreurs: {} }
    const rows = serverRows([AT, BE], [{ cachees: [], erreurs: {} }, hidden], KEY)
    expect(rows.find((r) => r.value === BE)?.conditions).toBe(hidden)
  })
})

describe('pendingValues — fusion avec la liste du serveur', () => {
  const server = serverRows([BE, FR], undefined, KEY)
  const [be, fr] = server.map((r) => r.uid)

  it('rien en attente : la liste du serveur, à son rang', () => {
    expect(mergeRows(server, NOTHING)).toEqual([
      { uid: be, value: BE, origin: 0, modified: false, deleted: false, conditions: undefined },
      { uid: fr, value: FR, origin: 1, modified: false, deleted: false, conditions: undefined },
    ])
  })

  it('une modification suit sa valeur quand une autre s’insère avant ; sans changement ailleurs, pas de repère', () => {
    const pending = withApplied(NOTHING, server, { uid: fr, base: FR }, { ...FR, libelle: 'République' }, undefined, newUid)!
    const rows = mergeRows(serverRows([AT, BE, FR], undefined, KEY), pending)
    expect(rows.map((r) => [r.value.code, r.value.libelle, r.modified, r.elsewhere])).toEqual([
      ['AT', 'Autriche', false, undefined],
      ['BE', 'Belgique', false, undefined],
      ['FR', 'République', true, undefined],
    ])
  })

  it('modifiée ici et ailleurs : la saisie reste, repérée ; appliquée de nouveau sur la version du serveur, le repère tombe', () => {
    const elsewhere = { ...FR, libelle: 'Frankreich' }
    const changed = serverRows([BE, elsewhere], undefined, KEY)
    const pending = withApplied(NOTHING, server, { uid: fr, base: FR }, { ...FR, libelle: 'République' }, undefined, newUid)!
    expect(mergeRows(changed, pending)[1]).toMatchObject({ value: { libelle: 'République' }, elsewhere: 'changed' })
    const kept = withApplied(pending, changed, { uid: fr, base: elsewhere }, { ...FR, libelle: 'République' }, undefined, newUid)!
    expect(mergeRows(changed, kept)[1].elsewhere).toBeUndefined()
  })

  it('supprimée ici, modifiée ailleurs : toujours marquée, et repérée ; supprimée des deux côtés : plus rien à faire', () => {
    const pending = withRemoved(NOTHING, server, { uid: be, base: BE })
    const changed = serverRows([{ ...BE, libelle: 'België' }, FR], undefined, KEY)
    expect(mergeRows(changed, pending)[0]).toMatchObject({ deleted: true, modified: false, value: { libelle: 'België' }, elsewhere: 'changed' })
    expect(mergeRows(serverRows([FR], undefined, KEY), pending)).toEqual([
      { uid: fr, value: FR, origin: 0, modified: false, deleted: false, conditions: undefined },
    ])
  })

  it('modifiée ici, supprimée ailleurs : gardée comme une valeur à recréer, repérée ; appliquée de nouveau, c’est une valeur nouvelle', () => {
    const draft = { ...FR, libelle: 'République' }
    const pending = withApplied(NOTHING, server, { uid: fr, base: FR }, draft, undefined, newUid)!
    const without = serverRows([BE], undefined, KEY)
    expect(mergeRows(without, pending)[1]).toEqual({
      uid: fr, value: draft, origin: null, modified: true, deleted: false, conditions: undefined, elsewhere: 'removed',
    })
    const again = withApplied(pending, without, { uid: fr }, draft, undefined, newUid)!
    expect(mergeRows(without, again)[1]).toEqual({ uid: 'n1', value: draft, origin: null, modified: true, deleted: false, conditions: undefined })
    // « Supprimer » sur cette ligne : il n'y a plus rien à supprimer sur le serveur.
    expect(withRemoved(pending, without, { uid: fr }).changes.size).toBe(0)
  })

  it('la valeur ouverte n’existe plus nulle part : rien n’est appliqué', () => {
    expect(withApplied(NOTHING, serverRows([BE], undefined, KEY), { uid: fr, base: FR }, { ...FR, libelle: 'x' }, undefined, newUid)).toBeNull()
  })

  it('valeur nouvelle : ajoutée, modifiable, retirée par « Supprimer »', () => {
    const added = withApplied(NOTHING, server, { uid: null }, { code: 'DE' }, undefined, newUid)!
    expect(mergeRows(server, added)[2]).toMatchObject({ uid: 'n1', value: { code: 'DE' }, origin: null })
    const edited = withApplied(added, server, { uid: 'n1' }, { code: 'DK' }, undefined, newUid)!
    expect(mergeRows(server, edited)[2].value).toEqual({ code: 'DK' })
    expect(mergeRows(server, withRemoved(edited, server, { uid: 'n1' }))).toHaveLength(2)
  })

  it('modifiée puis supprimée : la valeur saisie reste montrée, marquée supprimée', () => {
    const modified = withApplied(NOTHING, server, { uid: fr, base: FR }, { ...FR, libelle: 'République' }, undefined, newUid)!
    expect(mergeRows(server, withRemoved(modified, server, { uid: fr, base: FR }))[1]).toMatchObject({
      value: { libelle: 'République' }, modified: true, deleted: true,
    })
  })

  it('le repère de la liste est posé à la première modification, et tombe quand plus rien n’attend', () => {
    const values = [BE, FR]
    const first = settled(withRemoved(NOTHING, server, { uid: be, base: BE }), values)
    expect(first.since).toBe(values)
    const second = settled(withRemoved(first, server, { uid: fr, base: FR }), [AT])
    expect(second.since).toBe(values)
    expect(settled({ ...second, changes: new Map() }, values)).toBe(NOTHING)
  })
})
