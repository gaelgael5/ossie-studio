import { Suspense } from 'react'
import type { Dispatch, SetStateAction } from 'react'
import { useTranslation } from 'react-i18next'
import type { DefinitionCulture } from '../apiClient'
import { MarkdownView } from '../components/MarkdownView'
import { cultureOf } from '../culture'
import { lazyChunk } from '../lazyChunk'
import { useProposedCultures } from './managedCultures'

// Le terme dans d'autres cultures (epic b4ec4298, ticket 85b7abe2). Gael, 14/12/2026 :
// « prévoir une déclinaison du mot dans une autre culture. Dans la fiche tu ajoutes un
// bouton en haut pour ajouter la culture. Dans une culture tu as le mot, la définition et
// un exemple. » Une culture est un code BCP 47, comme la culture d'un compte
// (`culture.ts`) ; son nom vient du navigateur (`Intl.DisplayNames`), dans la langue de
// l'écran : aucune liste de noms n'est tenue ici. Le serveur contrôle le code, le terme
// obligatoire et l'unicité de la culture.
// 15/12/2026 : « dans la définition ajoute la possibilité de préciser la culture. Dans les
// synonymes ajoute également la possibilité de préciser la culture. Par défaut la culture
// c'est celle de l'utilisateur » — le même choix de culture (`CultureSelect`) sert au
// terme, aux synonymes et aux panneaux de culture.

const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

/** Les cultures proposées : les langues courantes, seules ou avec leur région. Un fichier
 *  écrit à la main peut en porter une autre (tout code BCP 47 valable) : elle s'affiche et
 *  reste choisie. */
export const LEXICON_CULTURES = [
  'ar', 'bg', 'ca', 'cs', 'da', 'de', 'de-AT', 'de-CH', 'de-DE', 'el', 'en', 'en-AU', 'en-CA',
  'en-GB', 'en-IE', 'en-IN', 'en-US', 'es', 'es-419', 'es-ES', 'es-MX', 'et', 'eu', 'fi', 'fr',
  'fr-BE', 'fr-CA', 'fr-CH', 'fr-FR', 'fr-LU', 'ga', 'he', 'hi', 'hr', 'hu', 'id', 'is', 'it',
  'it-CH', 'it-IT', 'ja', 'ko', 'lt', 'lv', 'mt', 'nb', 'nl', 'nl-BE', 'nl-NL', 'pl', 'pt',
  'pt-BR', 'pt-PT', 'ro', 'ru', 'sk', 'sl', 'sr', 'sv', 'th', 'tr', 'uk', 'vi', 'zh-CN', 'zh-TW',
]

/** Une culture en cours d'édition : `id` la distingue tant que son code n'est pas choisi. */
export interface CultureDraft extends DefinitionCulture {
  id: number
}

/** Le nom d'une culture dans la langue de l'écran (« Anglais (Royaume-Uni) »), sinon son code. */
export function cultureName(code: string, language: string): string {
  try {
    // « standard » : la région entre parenthèses (« anglais (Royaume-Uni) »), ce qui range
    // les variantes d'une langue ensemble ; « none » : rien plutôt qu'un nom inventé.
    const names = new Intl.DisplayNames([language], { type: 'language', languageDisplay: 'standard', fallback: 'none' })
    const name = names.of(code)
    if (name) return name.charAt(0).toLocaleUpperCase(language) + name.slice(1)
  } catch {
    // Code que le navigateur ne connaît pas : montré tel quel.
  }
  return code
}

/** La culture de la personne (celle de son compte), proposée par défaut pour le terme
 *  d'une nouvelle définition et pour un synonyme. */
export function userCulture(language: string): string {
  return cultureOf(language) ?? language
}

/** Vrai : un nom dans la culture `code` est dans la culture du terme — la même culture
 *  quand elle est choisie ; sinon (définition d'avant) la même langue que la détectée. */
export function followsTerm(code: string, termCulture: string, detected: string): boolean {
  if (termCulture) return code.toLowerCase() === termCulture.toLowerCase()
  return code.split('-')[0].toLowerCase() === detected
}

interface CultureSelectProps {
  id: string
  value: string
  onChange: (code: string) => void
  /** Les codes à ne pas proposer (déjà pris), en minuscules ; la valeur reste proposée. */
  taken?: ReadonlySet<string>
  /** Le libellé de l'option vide ; absent, pas d'option vide. */
  empty?: string
  /** Sans libellé visible (à côté d'une saisie). */
  label?: string
  autoFocus?: boolean
}

/** Le choix d'une culture : les cultures proposées par leur nom dans la langue de l'écran,
 *  avec leur code ; une valeur hors de la liste (écrite à la main, ou une culture qui n'est
 *  plus gérée) reste proposée. Les cultures gérées (Réglages) remplacent la liste complète. */
export function CultureSelect({ id, value, onChange, taken, empty, label, autoFocus }: CultureSelectProps) {
  const { i18n } = useTranslation()
  const language = i18n.language
  const proposed = useProposedCultures(LEXICON_CULTURES)
  const known = proposed.some((code) => code.toLowerCase() === value.toLowerCase())
  const codes = known || !value ? proposed : [value, ...proposed]
  const options = codes
    .filter((code) => code === value || !taken?.has(code.toLowerCase()))
    .map((code) => ({ code, name: cultureName(code, language) }))
    .sort((a, b) => a.name.localeCompare(b.name, language) || a.code.localeCompare(b.code))
  return (
    <select
      id={id}
      className="input"
      aria-label={label}
      // Le panneau que le bouton du haut vient d'ouvrir : le focus l'amène à l'écran.
      autoFocus={autoFocus}
      value={value}
      onChange={(e) => onChange(e.target.value)}
    >
      {empty !== undefined ? <option value="">{empty}</option> : null}
      {options.map((o) => (
        <option key={o.code} value={o.code}>
          {o.name === o.code ? o.code : `${o.name} — ${o.code}`}
        </option>
      ))}
    </select>
  )
}

/** Ce qui s'envoie au serveur : sans `id`, terme et exemple sans espaces de bord. */
export function culturesToSave(drafts: CultureDraft[]): DefinitionCulture[] {
  return drafts.map(({ culture, term, text, example }) => ({ culture, term: term.trim(), text, example: example.trim() }))
}

/** Chaque culture a son code et son terme : sinon, rien ne s'enregistre. */
export function culturesComplete(drafts: CultureDraft[]): boolean {
  return drafts.every((c) => c.culture && c.term.trim())
}

/** Dans la fiche en lecture : un panneau par culture, le terme, la définition et l'exemple. */
export function DefinitionCulturesReading({ cultures }: { cultures: DefinitionCulture[] }) {
  const { t, i18n } = useTranslation()
  return (
    <>
      {cultures.map((c) => {
        const name = cultureName(c.culture, i18n.language)
        return (
          <section key={c.culture} className="panel carto-section" aria-label={t('definitionCultureSection', { name })}>
            <h2 className="carto-detail-title">
              {name} <span className="pill carto-key">{c.culture}</span>
            </h2>
            <dl className="ref-import-run-facts">
              <dt>{t('definitionTerm')}</dt>
              <dd>{c.term}</dd>
              <dt>{t('definitionText')}</dt>
              <dd>
                {c.text ? (
                  <div className="carto-doc">
                    <MarkdownView markdown={c.text} label={`${t('definitionText')} — ${name}`} />
                  </div>
                ) : (
                  <span className="muted">—</span>
                )}
              </dd>
              <dt>{t('definitionCultureExample')}</dt>
              <dd className="definition-culture-example">{c.example || <span className="muted">—</span>}</dd>
            </dl>
          </section>
        )
      })}
    </>
  )
}

interface EditorProps {
  value: CultureDraft[]
  /** Mises à jour par fonction : l'éditeur de texte garde sa fonction d'un rendu à l'autre. */
  onChange: Dispatch<SetStateAction<CultureDraft[]>>
  /** La culture qui prend le focus : celle que « Ajouter une culture » vient de créer. */
  focusId: number | null
  /** La culture du terme : le terme y est déjà, elle n'est pas proposée. */
  termCulture: string
}

/** En édition : un panneau par culture, avec le choix de la culture, le terme, la
 *  définition (même éditeur que celle de la fiche), l'exemple, et « Retirer la culture ». */
export function DefinitionCulturesEditor({ value, onChange, focusId, termCulture }: EditorProps) {
  const { t, i18n } = useTranslation()
  const language = i18n.language
  const update = (id: number, patch: Partial<DefinitionCulture>) =>
    onChange((all) => all.map((c) => (c.id === id ? { ...c, ...patch } : c)))
  return (
    <>
      {value.map((c) => {
        const name = c.culture ? cultureName(c.culture, language) : t('definitionCultureNew')
        // Une culture déjà prise par un autre panneau, ou celle du terme, n'est plus proposée.
        const others = value.filter((o) => o.id !== c.id).map((o) => o.culture)
        const taken = new Set([...others, termCulture].map((code) => code.toLowerCase()))
        const id = `definition-culture-${c.id}`
        return (
          <section key={c.id} className="panel carto-section stack" aria-label={t('definitionCultureSection', { name })}>
            <div className="row">
              <h2 className="carto-detail-title">
                {name} {c.culture ? <span className="pill carto-key">{c.culture}</span> : null}
              </h2>
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onChange((all) => all.filter((o) => o.id !== c.id))}
              >
                {t('definitionCultureRemove')}
              </button>
            </div>
            <div className="form-grid">
              <div className="field">
                <label className="field-label" htmlFor={`${id}-code`}>
                  {t('definitionCulture')} <span className="text-danger">*</span>
                </label>
                <CultureSelect
                  id={`${id}-code`}
                  autoFocus={c.id === focusId}
                  value={c.culture}
                  taken={taken}
                  empty={t('definitionCultureChoose')}
                  onChange={(culture) => update(c.id, { culture })}
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor={`${id}-term`}>
                  {t('definitionTerm')} <span className="text-danger">*</span>
                </label>
                <input
                  id={`${id}-term`}
                  className="input"
                  value={c.term}
                  onChange={(e) => update(c.id, { term: e.target.value })}
                />
              </div>
            </div>
            <div className="field">
              <span className="field-label">{t('definitionText')}</span>
              <div className="carto-doc">
                <Suspense fallback={<p className="muted">{t('loading')}</p>}>
                  <MarkdownEditor
                    initial={c.text}
                    label={`${t('definitionText')} — ${name}`}
                    onReady={() => undefined}
                    onChange={(text) => update(c.id, { text })}
                  />
                </Suspense>
              </div>
            </div>
            <div className="field">
              <label className="field-label" htmlFor={`${id}-example`}>
                {t('definitionCultureExample')}
              </label>
              <textarea
                id={`${id}-example`}
                className="textarea"
                rows={2}
                value={c.example}
                placeholder={t('definitionCultureExamplePlaceholder')}
                onChange={(e) => update(c.id, { example: e.target.value })}
              />
            </div>
            <span className="field-hint">{t('definitionCultureHint')}</span>
          </section>
        )
      })}
    </>
  )
}
