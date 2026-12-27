import { act, render, screen } from '@testing-library/react'
import { createElement } from 'react'
import { useTranslation } from 'react-i18next'
import { expect, test } from 'vitest'
import i18n from './i18n'
import { fr } from './locales/fr'
import { en } from './locales/en'
import errorCodes from './errorCodes.json'
import problemCodes from './problemCodes.json'

function flatKeys(obj: Record<string, unknown>, prefix = ''): string[] {
  return Object.entries(obj).flatMap(([k, v]) =>
    typeof v === 'object' && v !== null
      ? flatKeys(v as Record<string, unknown>, `${prefix}${k}.`)
      : [`${prefix}${k}`],
  )
}

test('les clefs FR et EN sont strictement les mêmes', () => {
  const frKeys = flatKeys(fr.translation).sort()
  const enKeys = flatKeys(en.translation).sort()
  expect(frKeys).toEqual(enKeys)
})

// Ticket G1 (epic 0dcc66bc) : un texte anglais attendait `{{directory}}` quand l'appel passe
// `folder` ; la variable s'affichait telle quelle. Les deux langues d'une même clé doivent
// attendre les mêmes variables.

/** Les textes d'un arbre de traductions, à plat : clé pointée → texte. */
function flatTexts(obj: Record<string, unknown>, prefix = ''): [string, string][] {
  return Object.entries(obj).flatMap(([k, v]): [string, string][] =>
    typeof v === 'object' && v !== null
      ? flatTexts(v as Record<string, unknown>, `${prefix}${k}.`)
      : typeof v === 'string'
        ? [[`${prefix}${k}`, v]]
        : [],
  )
}

/** Les noms des variables `{{…}}` d'un texte, sans le format (`{{count, number}}` → count). */
function textVariables(text: string): string[] {
  const names = new Set<string>()
  for (const match of text.matchAll(/\{\{\s*([^},\s]+)[^}]*\}\}/g)) names.add(match[1])
  return [...names].sort()
}

test('les variables d’un texte se lisent sans leur format ni leurs répétitions', () => {
  expect(textVariables('Aucun dossier.')).toEqual([])
  expect(textVariables('{{folder}} puis {{folder}}')).toEqual(['folder'])
  expect(textVariables('{{count, number}} lignes dans {{ folder }}')).toEqual(['count', 'folder'])
})

test('pour chaque clé, les textes FR et EN attendent les mêmes variables', () => {
  const enTexts = new Map(flatTexts(en.translation))
  const differences: string[] = []
  for (const [key, frText] of flatTexts(fr.translation)) {
    const enText = enTexts.get(key)
    if (enText === undefined) continue
    const frVars = textVariables(frText).join(', ')
    const enVars = textVariables(enText).join(', ')
    if (frVars !== enVars) differences.push(`${key} : FR [${frVars}] ≠ EN [${enVars}]`)
  }
  expect(differences).toEqual([])
})

test('en anglais, la confirmation d’exclusion et la portée nomment le dossier', async () => {
  const before = i18n.language
  try {
    await i18n.changeLanguage('en')
    for (const folder of ['src/legacy', 'src/été & co', '<b>']) {
      for (const key of ['rawExcludeConfirm', 'rawScopeIn']) {
        const text = i18n.t(key, { folder })
        expect(text, key).toContain(folder)
        expect(text, key).not.toContain('{{')
      }
    }
  } finally {
    await i18n.changeLanguage(before)
  }
})

test('chaque code d’erreur a une traduction FR et EN', () => {
  const frErrors = fr.translation.errors as Record<string, string>
  const enErrors = en.translation.errors as Record<string, string>
  for (const code of errorCodes as string[]) {
    expect(frErrors[code], `FR manque pour ${code}`).toBeTruthy()
    expect(enErrors[code], `EN manque pour ${code}`).toBeTruthy()
  }
})

// Ticket G2 (epic 0dcc66bc) : un code de problème sans texte s'affichait brut sur la page de
// validation avant publication. La liste est relevée dans le serveur
// (`backend/tests/test_problem_codes.py`) ; chaque code a son texte dans la famille de clés
// que l'écran cherche (`problemMessage`).
test('chaque code de problème émis par le serveur a son texte FR et EN', () => {
  const frTexts = fr.translation as Record<string, unknown>
  const enTexts = en.translation as Record<string, unknown>
  const missing: string[] = []
  for (const [family, codes] of Object.entries(problemCodes)) {
    for (const code of codes) {
      const key = `${family}_${code}`
      if (typeof frTexts[key] !== 'string' || !frTexts[key]) missing.push(`FR ${key}`)
      if (typeof enTexts[key] !== 'string' || !enTexts[key]) missing.push(`EN ${key}`)
    }
  }
  expect(missing).toEqual([])
})

// Ticket A2-bis (epic 0dcc66bc) : sur la page Inscriptions, ce refus vient aussi d'un geste qui
// n'attribue aucun profil (accepter les inscriptions, retirer une configuration…) : de nouveaux
// comptes recevraient une équipe ou un profil que la personne ne peut pas donner. Le texte nomme
// ces gestes et renvoie à un administrateur, sans promettre de nommer l'équipe ou le profil.
test('le refus « au-delà de vos droits » décrit aussi les gestes de la page Inscriptions (ticket A2-bis)', () => {
  const frText = fr.translation.errors.grant_exceeds_own_rights
  for (const words of [
    'Sur la page Inscriptions',
    'accepter les inscriptions',
    'ajouter, modifier ou retirer une configuration',
    'une équipe ou un profil que vous ne pouvez pas donner vous-même',
    'Demandez à un administrateur',
  ]) {
    expect(frText).toContain(words)
  }
  const enText = en.translation.errors.grant_exceeds_own_rights
  for (const words of [
    'On the Sign-ups page',
    'accepting sign-ups',
    'adding, changing or removing a configuration',
    'a team or a profile you cannot give yourself',
    'Ask an administrator',
  ]) {
    expect(enText).toContain(words)
  }
})

test('le constat « identifiant inutilisable » décrit la règle réellement appliquée (ticket 01a26e81)', () => {
  // Le serveur refuse aussi espaces et caractères de contrôle (classifications,
  // certifications) et un identifiant de tag hors de sa forme (segments en minuscules) :
  // le texte ne doit pas promettre une règle plus large que le refus.
  const frText = fr.translation.validation_governance_id_invalid
  const enText = en.translation.validation_governance_id_invalid
  expect(frText).toContain('{{id}}')
  expect(frText).toMatch(/espace/)
  expect(frText).toMatch(/contrôle/)
  expect(frText).toMatch(/tag/)
  expect(frText).toMatch(/minuscules/)
  expect(enText).toContain('{{id}}')
  expect(enText).toMatch(/space/)
  expect(enText).toMatch(/control/)
  expect(enText).toMatch(/tag/)
  expect(enText).toMatch(/lowercase/)
})

test('chaque raison d’un objet gardé par la suppression en masse a sa traduction', () => {
  // Gael (13/12/2026) : « 60 objets gardés … cartoBulkKept_locked » — une raison sans
  // traduction s'affichait en code brut. Liste tenue avec `BulkDeleteResult.kept.reason`.
  const reasons = ['not_found', 'in_model', 'in_use', 'forbidden', 'locked', 'locked_type', 'locked_object', 'locked_end']
  const frTexts = fr.translation as Record<string, unknown>
  const enTexts = en.translation as Record<string, unknown>
  for (const reason of reasons) {
    expect(frTexts[`cartoBulkKept_${reason}`], `FR manque pour ${reason}`).toBeTruthy()
    expect(enTexts[`cartoBulkKept_${reason}`], `EN manque pour ${reason}`).toBeTruthy()
  }
})

// Montée d'i18next 23 → 27 et de react-i18next 15 → 18 (enabler 19077a6e) : les textes
// s'affichent comme avant. Valeurs relevées avec i18next 23 avant la montée.

/** Le résultat de `fn` dans une langue, la langue d'avant remise ensuite. */
async function inLanguage<T>(lng: string, fn: () => T): Promise<T> {
  const before = i18n.language
  try {
    await i18n.changeLanguage(lng)
    return fn()
  } finally {
    await i18n.changeLanguage(before)
  }
}

test('pluriels : 0, 1 et plusieurs donnent la même forme qu’avant, en français et en anglais', async () => {
  const counts = [0, 1, 5]
  const forms = (key: string) => counts.map((count) => i18n.t(key, { count }))
  // Le français met le singulier pour 0, l'anglais le pluriel ; `_zero` l'emporte s'il existe.
  expect(await inLanguage('fr-FR', () => [forms('pgChanges'), forms('pgErrors'), forms('commitFiles')])).toEqual([
    ['0 modification', '1 modification', '5 modifications'],
    ['0 erreur', '1 erreur', '5 erreurs'],
    ['Aucun fichier modifié', '1 fichier modifié', '5 fichiers modifiés'],
  ])
  expect(await inLanguage('en-GB', () => [forms('pgChanges'), forms('pgErrors'), forms('commitFiles')])).toEqual([
    ['0 changes', '1 change', '5 changes'],
    ['0 errors', '1 error', '5 errors'],
    ['No file changed', '1 file changed', '5 files changed'],
  ])
})

test('variables : la valeur s’affiche telle quelle ; absente, la variable reste écrite', async () => {
  expect(await inLanguage('fr-FR', () => [i18n.t('rawScopeIn', { folder: 'src/a & b' }), i18n.t('rawScopeIn')])).toEqual([
    'dans src/a & b',
    'dans {{folder}}',
  ])
  expect(await inLanguage('en-US', () => [i18n.t('rawScopeIn', { folder: 'src/a & b' }), i18n.t('rawScopeIn')])).toEqual([
    'in src/a & b',
    'in {{folder}}',
  ])
})

test('clé absente : la clé s’affiche ; une valeur par défaut, même vide, l’emporte', async () => {
  for (const lng of ['fr-FR', 'en-GB']) {
    expect(
      await inLanguage(lng, () => [
        i18n.t('cleInexistante'),
        i18n.t('errors.cleInexistante'),
        i18n.t('cleInexistante', { defaultValue: '' }),
        i18n.t('cleInexistante', { defaultValue: 'repli' }),
      ]),
    ).toEqual(['cleInexistante', 'errors.cleInexistante', '', 'repli'])
  }
})

function ScopeLabel({ folder }: { folder: string }) {
  const { t } = useTranslation()
  return createElement('p', { 'data-testid': 'scope' }, t('rawScopeIn', { folder }))
}

test('une variable qui contient du balisage s’affiche en texte, et le changement de langue met l’écran à jour', async () => {
  const before = i18n.language
  try {
    await act(() => i18n.changeLanguage('fr-FR'))
    render(createElement(ScopeLabel, { folder: '<b>gras</b> & co' }))
    const label = screen.getByTestId('scope')
    expect(label.textContent).toBe('dans <b>gras</b> & co')
    expect(label.querySelector('b')).toBeNull()
    await act(() => i18n.changeLanguage('en-GB'))
    expect(label.textContent).toBe('in <b>gras</b> & co')
    await act(() => i18n.changeLanguage('fr-CH'))
    expect(label.textContent).toBe('dans <b>gras</b> & co')
  } finally {
    await act(() => i18n.changeLanguage(before))
  }
})
