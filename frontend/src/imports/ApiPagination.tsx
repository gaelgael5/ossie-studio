import { useId } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { PAGINATION_MAX_PAGES, PAGINATION_MODES, withMode } from './apiPagination'
import type { ApiFormat, PaginationDraft, PaginationField, PaginationMode } from './apiPagination'

// Le réglage de pagination des formats d'API de l'onglet Imports (ticket 1d19915c),
// partagé par « API REST » et « GraphQL » comme le secret, le curl et « Tester »
// (`ApiSourceParts`). Le serveur lit toutes les pages à l'essai et à l'import ; « Tester »
// n'appelle que la première et dit si une page suivante a été trouvée. Le chemin des
// éléments désigne les enregistrements (décision du 3 décembre 2026) : il se montre et se
// règle dans tous les modes, « Aucune » compris.

/** La ligne du curl qui dit le mode de pagination (le curl est celui de la première page) ;
 * rien pour « Aucune », même avec un chemin des éléments. */
export function paginationNote(t: TFunction, doc: Record<string, unknown> | null): string {
  if (!doc || doc.mode === 'none') return ''
  const values = {
    param: String(doc.param ?? ''),
    first: Number(doc.first ?? 1),
    size: doc.size_param ? `, ${String(doc.size_param)}=${String(doc.size)}` : '',
    cursor: String(doc.cursor ?? ''),
    pageInfo: String(doc.page_info ?? ''),
    variable: String(doc.variable ?? 'after'),
    max: Number(doc.max_pages ?? 0),
  }
  return `# ${t(`refImportApiPaginationNote_${String(doc.mode)}`, values)}`
}

/** Le curl de la première page, précédé de la ligne de pagination. */
export function withPaginationNote(curl: string, note: string): string {
  return curl && note ? `${note}\n${curl}` : curl
}

function Text({
  id,
  label,
  hint,
  value,
  invalid,
  readOnly,
  placeholder,
  onChange,
}: {
  id: string
  label: string
  hint?: string
  value: string
  invalid: boolean
  readOnly: boolean
  placeholder?: string
  onChange: (value: string) => void
}) {
  return (
    <div className="field">
      <label className="field-label" htmlFor={id}>
        {label}
      </label>
      <input
        id={id}
        className="input mono"
        value={value}
        readOnly={readOnly}
        placeholder={placeholder}
        aria-invalid={invalid}
        onChange={(e) => onChange(e.target.value)}
      />
      {hint ? <span className="field-hint">{hint}</span> : null}
    </div>
  )
}

export function ApiPaginationFields({
  format,
  draft,
  onChange,
  readOnly,
  problems,
}: {
  format: ApiFormat
  draft: PaginationDraft
  onChange: (next: PaginationDraft) => void
  readOnly: boolean
  /** Les champs à corriger (`checkPagination`). */
  problems: PaginationField[]
}) {
  const { t } = useTranslation()
  const id = useId()
  const set = (patch: Partial<PaginationDraft>) => onChange({ ...draft, ...patch })
  const bad = (field: PaginationField) => problems.includes(field)
  const { mode } = draft
  // Le paramètre envoyé se nomme selon le mode : numéro de page, décalage ou curseur.
  const label = (name: PaginationField) =>
    name === 'param' && mode !== 'none' ? t(`refImportApiPaginationParam_${mode}`) : t(`refImportApiPagination_${name}`)
  const field = (key: keyof PaginationDraft, name: PaginationField, extra: { hint?: string; placeholder?: string } = {}) => (
    <Text
      id={`${id}-${name}`}
      label={label(name)}
      value={draft[key]}
      invalid={bad(name)}
      readOnly={readOnly}
      onChange={(value) => set({ [key]: value })}
      {...extra}
    />
  )
  return (
    <fieldset className="fieldset">
      <legend>{t('refImportApiPagination')}</legend>
      <div className="form-grid">
        <div className="field">
          <label className="field-label" htmlFor={`${id}-mode`}>
            {t('refImportApiPaginationMode')}
          </label>
          <select
            id={`${id}-mode`}
            className="select"
            value={mode}
            disabled={readOnly}
            aria-invalid={bad('mode')}
            onChange={(e) => onChange(withMode(draft, e.target.value as PaginationMode))}
          >
            {PAGINATION_MODES[format].map((m) => (
              <option key={m} value={m}>
                {t(`refImportApiPaginationMode_${m}`)}
              </option>
            ))}
            {!PAGINATION_MODES[format].includes(mode) ? <option value={mode}>{mode}</option> : null}
          </select>
          <span className="field-hint">{t(`refImportApiPaginationHint_${mode}`, { defaultValue: '' })}</span>
        </div>
        {/* Dans tous les modes : il désigne les enregistrements, avec ou sans pagination. */}
        {field('items', 'items', {
          hint: t(format === 'graphql' ? 'refImportApiPaginationItemsHintGraphql' : 'refImportApiPaginationItemsHint'),
          placeholder: format === 'graphql' ? 'pays.nodes' : 'items',
        })}
        {mode === 'page' ? (
          <>
            {field('param', 'param', { placeholder: 'page' })}
            <div className="field">
              <label className="field-label" htmlFor={`${id}-first`}>
                {t('refImportApiPagination_first')}
              </label>
              <select
                id={`${id}-first`}
                className="select"
                value={draft.first}
                disabled={readOnly}
                aria-invalid={bad('first')}
                onChange={(e) => set({ first: e.target.value })}
              >
                <option value="1">1</option>
                <option value="0">0</option>
              </select>
            </div>
            {field('sizeParam', 'size_param', { placeholder: 'per_page', hint: t('refImportApiPaginationSizeOptional') })}
            {field('size', 'size', { placeholder: '50' })}
          </>
        ) : null}
        {mode === 'offset' ? (
          <>
            {field('param', 'param', { placeholder: 'offset' })}
            {field('sizeParam', 'size_param', { placeholder: 'limit' })}
            {field('size', 'size', { placeholder: '50' })}
          </>
        ) : null}
        {mode === 'cursor' ? (
          <>
            {field('cursor', 'cursor', { placeholder: 'meta.next_cursor' })}
            {field('param', 'param', { placeholder: 'cursor' })}
          </>
        ) : null}
        {mode === 'relay' ? (
          <>
            {field('pageInfo', 'page_info', { placeholder: 'pays.pageInfo' })}
            {field('variable', 'variable', { placeholder: 'after', hint: t('refImportApiPaginationVariableHint') })}
          </>
        ) : null}
        {mode !== 'none'
          ? field('maxPages', 'max_pages', { hint: t('refImportApiPaginationMaxHint', { max: PAGINATION_MAX_PAGES }) })
          : null}
      </div>
      {problems.length > 0 ? (
        <p className="field-error text-danger" role="alert">
          {t('refImportApiPaginationInvalid', {
            fields: problems.map((p) => (p === 'mode' ? t('refImportApiPaginationMode') : label(p))).join(', '),
          })}
        </p>
      ) : null}
    </fieldset>
  )
}
