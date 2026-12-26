import { describe, expect, it } from 'vitest'
import { NOTHING, mergeRows, serverRows, settled, withApplied, withMineKept, withRemoved, withServerTaken, withoutSent } from './pendingValues'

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

// Décision de Gael (9 décembre 2026, ticket 24b501cf) : chaque conflit se tranche, sa
// version ou celle du serveur, avant d'enregistrer.
describe('pendingValues — trancher un conflit (décision de Gael, ticket 24b501cf)', () => {
  const server = serverRows([BE, FR], undefined, KEY)
  const [be, fr] = server.map((r) => r.uid)
  const mine = { ...FR, libelle: 'République' }
  const modified = withApplied(NOTHING, server, { uid: fr, base: FR }, mine, undefined, newUid)!
  const changedFr = serverRows([BE, { ...FR, libelle: 'Frankreich' }], undefined, KEY)
  const withoutFr = serverRows([BE], undefined, KEY)

  it('modifiée ici et ailleurs, ma version gardée : la saisie reste, rapportée à la version du serveur, plus de conflit', () => {
    expect(mergeRows(changedFr, modified)[1].elsewhere).toBe('changed')
    const kept = withMineKept(modified, changedFr, fr, newUid)
    expect(mergeRows(changedFr, kept)[1]).toEqual({
      uid: fr, value: mine, origin: 1, modified: true, deleted: false, conditions: undefined, elsewhere: undefined,
    })
    // Le serveur change encore cette valeur : c'est un nouveau conflit.
    const again = serverRows([BE, { ...FR, libelle: 'Francia' }], undefined, KEY)
    expect(mergeRows(again, kept)[1].elsewhere).toBe('changed')
  })

  it('modifiée ici et ailleurs, version du serveur prise : la modification est abandonnée, la ligne est celle du serveur', () => {
    const taken = withServerTaken(modified, fr)
    expect(taken.changes.size).toBe(0)
    expect(mergeRows(changedFr, taken)[1]).toEqual({
      uid: fr, value: { ...FR, libelle: 'Frankreich' }, origin: 1, modified: false, deleted: false, conditions: undefined,
    })
    expect(settled(taken, [BE])).toBe(NOTHING)
  })

  it('supprimée ici, modifiée ailleurs : ma version garde la suppression ; celle du serveur rend la valeur', () => {
    const removed = withRemoved(NOTHING, server, { uid: be, base: BE })
    const changedBe = serverRows([{ ...BE, libelle: 'België' }, FR], undefined, KEY)
    expect(mergeRows(changedBe, withMineKept(removed, changedBe, be, newUid))[0]).toMatchObject({ deleted: true, elsewhere: undefined })
    expect(mergeRows(changedBe, withServerTaken(removed, be))[0]).toMatchObject({
      deleted: false, modified: false, value: { libelle: 'België' },
    })
  })

  it('modifiée ici, supprimée ailleurs : ma version devient une valeur nouvelle ; celle du serveur retire la ligne', () => {
    expect(mergeRows(withoutFr, modified)[1].elsewhere).toBe('removed')
    const kept = withMineKept(modified, withoutFr, fr, newUid)
    expect(kept.changes.size).toBe(0)
    expect(mergeRows(withoutFr, kept)[1]).toEqual({ uid: 'n1', value: mine, origin: null, modified: true, deleted: false, conditions: undefined })
    expect(mergeRows(withoutFr, withServerTaken(modified, fr))).toHaveLength(1)
  })

  it('une valeur sans modification en attente : rien ne change', () => {
    expect(withMineKept(modified, changedFr, be, newUid)).toBe(modified)
    expect(withServerTaken(modified, be)).toBe(modified)
  })
})

// Bug C13 : au retour d'un enregistrement, seul ce qui est parti cesse d'attendre.
describe('pendingValues — retour d’un enregistrement (bug C13)', () => {
  const at = (values: Record<string, unknown>[], key: string[] = KEY) => serverRows(values, undefined, key)

  it('rien d’appliqué pendant l’envoi : plus rien n’attend', () => {
    const before = at([BE, FR])
    const sent = settled(withApplied(NOTHING, before, { uid: null }, AT, undefined, newUid)!, [BE, FR])
    expect(withoutSent(sent, sent, at([BE, FR, AT]), [BE, FR, AT], newUid)).toBe(NOTHING)
  })

  it('une modification appliquée pendant l’envoi reste, rapportée à la liste relue', () => {
    const before = at([BE, FR])
    const sent = settled(withApplied(NOTHING, before, { uid: null }, AT, undefined, newUid)!, [BE, FR])
    const fr = before[1].uid
    const current = withApplied(sent, before, { uid: fr }, { ...FR, libelle: 'République' }, undefined, newUid)!
    const values = [BE, FR, AT]
    const next = withoutSent(current, sent, at(values), values, newUid)
    expect(next.added).toEqual([])
    expect(next.since).toBe(values)
    expect(mergeRows(at(values), next).map((r) => [r.value, r.modified, r.elsewhere])).toEqual([
      [BE, false, undefined],
      [{ ...FR, libelle: 'République' }, true, undefined],
      [AT, false, undefined],
    ])
  })

  it('référentiel sans clé : la valeur ajoutée puis modifiée pendant l’envoi devient la modification de la valeur enregistrée', () => {
    const before = at([{ n: 1 }], [])
    const sent = settled(withApplied(NOTHING, before, { uid: null }, { n: 2 }, undefined, () => 'a1')!, [{ n: 1 }])
    const current = withApplied(sent, before, { uid: 'a1' }, { n: 3 }, undefined, newUid)!
    const values = [{ n: 1 }, { n: 2 }]
    const next = withoutSent(current, sent, at(values, []), values, newUid)
    expect(mergeRows(at(values, []), next).map((r) => [r.value, r.modified])).toEqual([
      [{ n: 1 }, false],
      [{ n: 3 }, true],
    ])
  })

  it('ajoutée, envoyée, puis supprimée pendant l’envoi : la valeur enregistrée est à supprimer', () => {
    const before = at([BE])
    const sent = settled(withApplied(NOTHING, before, { uid: null }, AT, undefined, () => 'a1')!, [BE])
    const current = withRemoved(sent, before, { uid: 'a1' })
    const values = [BE, AT]
    const next = withoutSent(current, sent, at(values), values, newUid)
    expect(mergeRows(at(values), next).map((r) => [r.value, r.deleted])).toEqual([
      [BE, false],
      [AT, true],
    ])
  })
})
