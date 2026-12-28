import { useId, useState, type ReactNode } from 'react'
import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratFilesCatalogKey, ContratFilesColumn, ContratFilesFile, ContratFilesValueList } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'
import { sameFormValue } from '../formEdits'
import { UnsavedCloseDialog, useUnsaved } from '../referentiels/unsaved'
import { ColumnMetadataSection, metadataOf } from './FilesMetadata'
import { listLosses, obligationLabel, typeLabel, useApplyWrite, type SpecContext } from './filesSpec'

// Fenêtres de saisie d'un contrat de fichiers (ticket c568a195) : un fichier (en-tête et
// forme), une colonne (avec la colonne qui contient une liste et son catalogue de clés), une
// liste de valeurs. Chacune écrit d'un coup à « Enregistrer » ; le serveur contrôle et
// refuse avec son message, rien n'est écrit (critère 6).

// Les séparateurs proposés ; « Autre » laisse saisir le sien.
const SEPARATORS = [';', ',', '|', '\t'] as const
const OTHER = 'other'
const ENCODINGS = ['utf-8', 'iso-8859-1', 'windows-1252']

/** Vrai quand `values` diffère de ce qu'il valait à l'ouverture de la fenêtre : une saisie
 *  revenue à sa valeur de départ ne compte pas. */
export function useChangedSinceOpen(values: unknown): boolean {
  const [initial] = useState(values)
  return !sameFormValue(values, initial)
}

/** Garde de sortie d'une fenêtre de saisie (ticket 2 de l'epic « Ne jamais perdre une
 *  saisie ») : `dirty`, une saisie diffère de l'ouverture ; `save`, l'enregistrement de la
 *  fenêtre, qui rejette en cas d'échec (la fenêtre montre alors son erreur). */
export interface DialogGuard {
  dirty: boolean
  save: () => Promise<unknown>
  /** Faux quand « Enregistrer et quitter » ne doit pas être proposé (une confirmation reste à
   *  donner dans la fenêtre) ; par défaut, `canSave`. */
  saveable?: boolean
}

export function Dialog({
  title,
  busy,
  canSave,
  error,
  onSave,
  onClose,
  saveLabel,
  className,
  guard,
  children,
}: {
  title: string
  busy: boolean
  canSave: boolean
  error: unknown
  onSave: () => void
  onClose: () => void
  /** Le libellé du bouton qui écrit ; « Enregistrer » par défaut. */
  saveLabel?: string
  className?: string
  /** Sans elle, la fenêtre se ferme et se quitte sans rien demander. */
  guard?: DialogGuard
  children: ReactNode
}) {
  const { t } = useTranslation()
  const id = useId()
  const dirty = guard?.dirty ?? false
  const saveable = canSave && (guard?.saveable ?? true)
  // Quitter la page avec la fenêtre ouverte et modifiée : la garde de la page le demande.
  useUnsaved(`contrat-dialog:${id}`, { label: title, dirty, saveable }, () => guard?.save() ?? Promise.resolve())
  // « Annuler » avec une saisie en cours : Rester, Quitter sans enregistrer, Enregistrer et quitter.
  const [closing, setClosing] = useState(false)
  const [closeSaving, setCloseSaving] = useState(false)
  const close = () => (dirty ? setClosing(true) : onClose())
  const saveAndClose = () => {
    if (!guard) return
    setCloseSaving(true)
    // Réussi, la fenêtre se ferme d'elle-même (son enregistrement appelle `onClose`) ; refusé,
    // elle reste ouverte avec la saisie et son erreur.
    guard
      .save()
      .catch(() => setClosing(false))
      .finally(() => setCloseSaving(false))
  }
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={['panel modal-panel stack', className].filter(Boolean).join(' ')}
        onSubmit={(e) => {
          e.preventDefault()
          onSave()
        }}
      >
        <h2>{title}</h2>
        {children}
        <ErrorList messages={error ? errorMessages(t, error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={close}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="submit" className="btn btn-primary" busy={busy} busyText={t('contratSaving')} disabled={!canSave}>
            {saveLabel ?? t('save')}
          </BusyButton>
        </div>
      </form>
      {closing ? (
        <UnsavedCloseDialog
          label={title}
          saving={closeSaving}
          onStay={() => setClosing(false)}
          onDiscard={onClose}
          onSave={saveable ? saveAndClose : undefined}
        />
      ) : null}
    </div>
  )
}

// --- Fichier ----------------------------------------------------------------------------

export function FileDialog({ ctx, file, onClose }: { ctx: SpecContext; file: ContratFilesFile | null; onClose: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const shape = file?.shape
  const [key, setKey] = useState(file?.key ?? '')
  const [name, setName] = useState(file?.name ?? '')
  const [description, setDescription] = useState(file?.description ?? '')
  const [emitters, setEmitters] = useState<string[]>(file?.emitters ?? [])
  const [namePattern, setNamePattern] = useState(file?.name_pattern ?? '')
  const [kind, setKind] = useState(shape?.kind ?? ctx.spec.shapes[0] ?? 'separateur')
  const initialSeparator = shape?.separator ?? ';'
  const [separatorChoice, setSeparatorChoice] = useState<string>(
    (SEPARATORS as readonly string[]).includes(initialSeparator) ? initialSeparator : OTHER,
  )
  const [otherSeparator, setOtherSeparator] = useState((SEPARATORS as readonly string[]).includes(initialSeparator) ? '' : initialSeparator)
  const [encoding, setEncoding] = useState(shape?.encoding ?? 'utf-8')
  const [bom, setBom] = useState(shape?.bom ?? false)
  const [header, setHeader] = useState(shape?.header ?? false)
  const [quote, setQuote] = useState(shape?.quote ?? '')
  const [escape, setEscape] = useState(shape?.escape ?? '')
  const save = useMutation({
    mutationFn: () =>
      api.putContratFilesFile(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, key.trim(), {
        name: name.trim(),
        description: description.trim(),
        // Dans l'ordre des parties du contrat, quel que soit l'ordre des clics.
        emitters: ctx.spec.spec.parties.map((p) => p.key).filter((k) => emitters.includes(k)),
        name_pattern: namePattern.trim(),
        shape: {
          kind,
          separator: separatorChoice === OTHER ? otherSeparator : separatorChoice,
          encoding: encoding.trim(),
          bom,
          header,
          quote,
          escape,
        },
        create: file === null,
      }),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  const parties = ctx.spec.spec.parties
  const dirty = useChangedSinceOpen({
    key, name, description, emitters, namePattern, kind, separatorChoice, otherSeparator, encoding, bom, header, quote, escape,
  })
  return (
    <Dialog
      title={file ? t('contratFilesFileTitleEdit', { name: file.name || file.key }) : t('contratFilesFileTitleNew')}
      busy={save.isPending}
      canSave={Boolean(key.trim())}
      error={save.error}
      onSave={() => save.mutate()}
      onClose={onClose}
      guard={{ dirty, save: () => save.mutateAsync() }}
    >
      <div className="contrat-files-form-grid">
        <label className="field">
          <span className="field-label">{t('contratFilesFileKey')}</span>
          <input
            className="input mono"
            value={key}
            disabled={file !== null}
            autoFocus={file === null}
            onChange={(e) => setKey(e.target.value.toLowerCase())}
          />
          <span className="field-hint">{t('contratFilesKeyHelp')}</span>
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesFileName')}</span>
          <input className="input" value={name} autoFocus={file !== null} onChange={(e) => setName(e.target.value)} />
        </label>
      </div>
      <label className="field">
        <span className="field-label">{t('contratFilesFileDescription')}</span>
        <textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <fieldset className="contrat-files-fieldset">
        <legend className="field-label">{t('contratFilesEmitters')}</legend>
        {parties.length === 0 ? <p className="muted small">{t('contratFilesNoPartyYet')}</p> : null}
        <div className="row">
          {parties.map((party) => (
            <label key={party.key} className="check">
              <input
                type="checkbox"
                checked={emitters.includes(party.key)}
                onChange={(e) => setEmitters(e.target.checked ? [...emitters, party.key] : emitters.filter((k) => k !== party.key))}
              />
              <span>{party.name || party.key}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <label className="field">
        <span className="field-label">{t('contratFilesNamePattern')}</span>
        <input className="input mono" value={namePattern} onChange={(e) => setNamePattern(e.target.value)} />
        <span className="field-hint">{t('contratFilesNamePatternHelp')}</span>
      </label>
      <fieldset className="contrat-files-fieldset stack stack-tight">
        <legend className="field-label">{t('contratFilesShape')}</legend>
        <div className="contrat-files-form-grid">
          <label className="field">
            <span className="field-label">{t('contratFilesShapeKind')}</span>
            <select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
              {ctx.spec.shapes.map((s) => (
                <option key={s} value={s}>
                  {t(`contratFilesShapeKindLabel.${s}`, { defaultValue: s })}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span className="field-label">{t('contratFilesSeparator')}</span>
            <select className="input" value={separatorChoice} onChange={(e) => setSeparatorChoice(e.target.value)}>
              {SEPARATORS.map((s) => (
                <option key={s} value={s}>
                  {s === '\t' ? t('contratFilesTab') : s}
                </option>
              ))}
              <option value={OTHER}>{t('contratFilesSeparatorOther')}</option>
            </select>
          </label>
          {separatorChoice === OTHER ? (
            <label className="field">
              <span className="field-label">{t('contratFilesSeparatorOtherLabel')}</span>
              <input className="input mono" value={otherSeparator} maxLength={10} onChange={(e) => setOtherSeparator(e.target.value)} />
            </label>
          ) : null}
          <label className="field">
            <span className="field-label">{t('contratFilesEncoding')}</span>
            <input className="input mono" list="contrat-files-encodings" value={encoding} onChange={(e) => setEncoding(e.target.value)} />
            <datalist id="contrat-files-encodings">
              {ENCODINGS.map((e) => (
                <option key={e} value={e} />
              ))}
            </datalist>
          </label>
          <label className="field">
            <span className="field-label">{t('contratFilesQuote')}</span>
            <input className="input mono" value={quote} maxLength={1} onChange={(e) => setQuote(e.target.value)} />
            <span className="field-hint">{t('contratFilesQuoteHelp')}</span>
          </label>
          <label className="field">
            <span className="field-label">{t('contratFilesEscape')}</span>
            <input className="input mono" value={escape} maxLength={1} onChange={(e) => setEscape(e.target.value)} />
            <span className="field-hint">{t('contratFilesEscapeHelp')}</span>
          </label>
        </div>
        <label className="check">
          <input type="checkbox" checked={bom} onChange={(e) => setBom(e.target.checked)} />
          <span>{t('contratFilesBom')}</span>
        </label>
        <label className="check">
          <input type="checkbox" checked={header} onChange={(e) => setHeader(e.target.checked)} />
          <span>{t('contratFilesHeader')}</span>
        </label>
      </fieldset>
    </Dialog>
  )
}

// --- Colonne ----------------------------------------------------------------------------

/** Une ligne du catalogue en cours de saisie ; `id` tient la ligne quand la clé change. */
type KeyRow = ContratFilesCatalogKey & { id: number }

export function ColumnDialog({
  ctx,
  file,
  column,
  onClose,
}: {
  ctx: SpecContext
  file: ContratFilesFile
  column: ContratFilesColumn | null
  onClose: () => void
}) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [name, setName] = useState(column?.name ?? '')
  const [type, setType] = useState(column?.type ?? ctx.spec.column_types[0] ?? 'texte')
  const [length, setLength] = useState(column?.length != null ? String(column.length) : '')
  const [format, setFormat] = useState(column?.format ?? '')
  const [example, setExample] = useState(column?.example ?? '')
  const [description, setDescription] = useState(column?.description ?? '')
  const [obligation, setObligation] = useState(column?.obligation ?? 'facultative')
  const [listKey, setListKey] = useState(column?.list_key ?? '')
  const multiple = column?.multiple ?? null
  const [isMultiple, setIsMultiple] = useState(multiple !== null)
  const [separator, setSeparator] = useState(multiple?.separator ?? '|')
  const [isPairs, setIsPairs] = useState(Boolean(multiple?.pair))
  const [pair, setPair] = useState(multiple?.pair || '=')
  const [keys, setKeys] = useState<KeyRow[]>((multiple?.keys ?? []).map((k, id) => ({ ...k, id })))
  const [nextId, setNextId] = useState(keys.length)
  const [initialMetadata] = useState(() => (column ? metadataOf(ctx, file.key, column.name) : []))
  const [metadata, setMetadata] = useState(initialMetadata)
  const save = useMutation({
    mutationFn: () =>
      api.putContratFilesColumn(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, file.key, {
        column: {
          name: name.trim(),
          type,
          length: length.trim() ? Number(length) : null,
          format: format.trim(),
          example: example.trim(),
          description: description.trim(),
          obligation,
          list_key: listKey,
          multiple: isMultiple
            ? {
                separator,
                pair: isPairs ? pair : '',
                keys: isPairs
                  ? keys.map((k) => ({ key: k.key.trim(), type: k.type, format: k.format.trim(), list_key: k.list_key, description: k.description.trim() }))
                  : [],
              }
            : null,
        },
        previous: column?.name ?? '',
        // Envoyées seulement si elles ont changé (ticket f48544d8) : absentes, le serveur garde
        // celles en place. Un fichier de métadonnées illisible n'est ainsi pas réécrit quand on
        // ne modifie que la colonne.
        metadata: metadata === initialMetadata ? undefined : metadata,
      }),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  const lists = ctx.spec.spec.lists
  const setKeyRow = (id: number, change: Partial<ContratFilesCatalogKey>) => setKeys(keys.map((k) => (k.id === id ? { ...k, ...change } : k)))
  const dirty = useChangedSinceOpen({
    name, type, length, format, example, description, obligation, listKey, isMultiple, separator, isPairs, pair, keys, metadata,
  })
  return (
    <Dialog
      title={column ? t('contratFilesColumnTitleEdit', { name: column.name }) : t('contratFilesColumnTitleNew', { file: file.name || file.key })}
      busy={save.isPending}
      canSave={Boolean(name.trim())}
      error={save.error}
      onSave={() => save.mutate()}
      onClose={onClose}
      guard={{ dirty, save: () => save.mutateAsync() }}
    >
      <div className="contrat-files-form-grid">
        <label className="field">
          <span className="field-label">{t('contratFilesColumnName')}</span>
          <input className="input" value={name} autoFocus onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesColumnType')}</span>
          <select className="input" value={type} onChange={(e) => setType(e.target.value)}>
            {ctx.spec.column_types.map((value) => (
              <option key={value} value={value}>
                {typeLabel(t, value)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesColumnLength')}</span>
          <input className="input mono" type="number" min={1} step={1} value={length} onChange={(e) => setLength(e.target.value)} />
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesColumnFormat')}</span>
          <input className="input mono" value={format} onChange={(e) => setFormat(e.target.value)} />
          <span className="field-hint">{t('contratFilesColumnFormatHelp')}</span>
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesColumnObligation')}</span>
          <select className="input" value={obligation} onChange={(e) => setObligation(e.target.value)}>
            {ctx.spec.obligations.map((value) => (
              <option key={value} value={value}>
                {obligationLabel(t, value)}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesColumnList')}</span>
          <select className="input" value={listKey} onChange={(e) => setListKey(e.target.value)}>
            <option value="">{t('contratFilesNoList')}</option>
            {lists.map((l) => (
              <option key={l.key} value={l.key}>
                {l.name || l.key}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesColumnExample')}</span>
          <input className="input mono" value={example} onChange={(e) => setExample(e.target.value)} />
        </label>
      </div>
      <label className="field">
        <span className="field-label">{t('contratFilesColumnDescription')}</span>
        <textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <fieldset className="contrat-files-fieldset stack stack-tight">
        <legend className="field-label">{t('contratFilesMultipleLegend')}</legend>
        <label className="check">
          <input type="checkbox" checked={isMultiple} onChange={(e) => setIsMultiple(e.target.checked)} />
          <span>{t('contratFilesMultiple')}</span>
        </label>
        {isMultiple ? (
          <>
            <div className="contrat-files-form-grid">
              <label className="field">
                <span className="field-label">{t('contratFilesMultipleSeparator')}</span>
                <input className="input mono" value={separator} maxLength={10} onChange={(e) => setSeparator(e.target.value)} />
              </label>
              {isPairs ? (
                <label className="field">
                  <span className="field-label">{t('contratFilesPairSeparator')}</span>
                  <input className="input mono" value={pair} maxLength={10} onChange={(e) => setPair(e.target.value)} />
                </label>
              ) : null}
            </div>
            <label className="check">
              <input type="checkbox" checked={isPairs} onChange={(e) => setIsPairs(e.target.checked)} />
              <span>{t('contratFilesPairs')}</span>
            </label>
            {isPairs ? (
              <div className="stack stack-tight">
                <span className="field-label">{t('contratFilesCatalog')}</span>
                {keys.length > 0 ? (
                  <div className="table-wrap">
                    <table className="table contrat-files-table" aria-label={t('contratFilesCatalog')}>
                      <thead>
                        <tr>
                          <th>{t('contratFilesCatalogKey')}</th>
                          <th>{t('contratFilesColumnType')}</th>
                          <th>{t('contratFilesColumnFormat')}</th>
                          <th>{t('contratFilesColumnList')}</th>
                          <th>{t('contratFilesColumnDescription')}</th>
                          <th />
                        </tr>
                      </thead>
                      <tbody>
                        {keys.map((k, rank) => (
                          <tr key={k.id}>
                            <td>
                              <input
                                className="input mono"
                                aria-label={t('contratFilesCatalogKeyAt', { rank: rank + 1 })}
                                value={k.key}
                                onChange={(e) => setKeyRow(k.id, { key: e.target.value })}
                              />
                            </td>
                            <td>
                              <select
                                className="input"
                                aria-label={t('contratFilesCatalogTypeAt', { rank: rank + 1 })}
                                value={k.type}
                                onChange={(e) => setKeyRow(k.id, { type: e.target.value })}
                              >
                                {ctx.spec.column_types.map((value) => (
                                  <option key={value} value={value}>
                                    {typeLabel(t, value)}
                                  </option>
                                ))}
                              </select>
                            </td>
                            <td>
                              <input
                                className="input mono"
                                aria-label={t('contratFilesCatalogFormatAt', { rank: rank + 1 })}
                                value={k.format}
                                onChange={(e) => setKeyRow(k.id, { format: e.target.value })}
                              />
                            </td>
                            <td>
                              <select
                                className="input"
                                aria-label={t('contratFilesCatalogListAt', { rank: rank + 1 })}
                                value={k.list_key}
                                onChange={(e) => setKeyRow(k.id, { list_key: e.target.value })}
                              >
                                <option value="">{t('contratFilesNoList')}</option>
                                {lists.map((l) => (
                                  <option key={l.key} value={l.key}>
                                    {l.name || l.key}
                                  </option>
                                ))}
                              </select>
                            </td>
                            <td>
                              <input
                                className="input"
                                aria-label={t('contratFilesCatalogDescriptionAt', { rank: rank + 1 })}
                                value={k.description}
                                onChange={(e) => setKeyRow(k.id, { description: e.target.value })}
                              />
                            </td>
                            <td>
                              <IconButton
                                icon="remove"
                                label={t('contratFilesRemoveCatalogKey', { key: k.key || rank + 1 })}
                                onClick={() => setKeys(keys.filter((other) => other.id !== k.id))}
                              />
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}
                <div className="row">
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setKeys([...keys, { id: nextId, key: '', type: ctx.spec.column_types[0] ?? 'texte', format: '', list_key: '', description: '' }])
                      setNextId(nextId + 1)
                    }}
                  >
                    {t('contratFilesAddCatalogKey')}
                  </button>
                </div>
              </div>
            ) : null}
          </>
        ) : null}
      </fieldset>
      <ColumnMetadataSection ctx={ctx} items={metadata} onChange={setMetadata} />
    </Dialog>
  )
}

// --- Liste de valeurs -------------------------------------------------------------------

// `original` : le nom d'une valeur déjà enregistrée ; en changer le texte la renomme (ses
// règles suivent, ticket a7bf1580). Une ligne ajoutée n'en a pas : c'est une nouvelle valeur.
type ValueRow = { id: number; value: string; description: string; original?: string }

export function ListDialog({ ctx, list, onClose }: { ctx: SpecContext; list: ContratFilesValueList | null; onClose: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyWrite(ctx.spaceId, ctx.branchId, ctx.contractKey)
  const [key, setKey] = useState(list?.key ?? '')
  const [name, setName] = useState(list?.name ?? '')
  const [description, setDescription] = useState(list?.description ?? '')
  const [values, setRows] = useState<ValueRow[]>((list?.values ?? []).map((v, id) => ({ ...v, id, original: v.value })))
  const [nextId, setNextId] = useState(values.length)
  // Retirer une valeur qui sert dans les règles les supprime aussi : c'est dit, et confirmé,
  // avant d'écrire (ticket ec7c80e2, critère 6). Renommer la garde (ticket a7bf1580).
  const [confirming, setConfirming] = useState(false)
  const renames = values.flatMap((v) => (v.original !== undefined && v.value.trim() && v.value.trim() !== v.original ? [{ old: v.original, new: v.value.trim() }] : []))
  const kept = new Set([...values.map((v) => v.value.trim()), ...renames.map((r) => r.old)])
  const losses = list ? listLosses(ctx.spec.spec, list.key, kept) : []
  const setValues = (next: ValueRow[]) => {
    setRows(next)
    setConfirming(false)
  }
  const save = useMutation({
    mutationFn: () =>
      api.putContratFilesList(ctx.spaceId, ctx.branchId, ctx.contractKey, ctx.version, key.trim(), {
        name: name.trim(),
        description: description.trim(),
        values: values.map((v) => ({ value: v.value.trim(), description: v.description.trim() })),
        create: list === null,
        renames,
      }),
    onSuccess: async (written) => {
      await apply(written)
      onClose()
    },
  })
  const setRow = (id: number, change: Partial<ValueRow>) => setValues(values.map((v) => (v.id === id ? { ...v, ...change } : v)))
  const dirty = useChangedSinceOpen({ key, name, description, values })
  return (
    <Dialog
      title={list ? t('contratFilesListTitleEdit', { name: list.name || list.key }) : t('contratFilesListTitleNew')}
      busy={save.isPending}
      canSave={Boolean(key.trim())}
      error={save.error}
      onSave={() => (losses.length > 0 && !confirming ? setConfirming(true) : save.mutate())}
      saveLabel={losses.length > 0 && confirming ? t('contratFilesListLossSave') : undefined}
      onClose={onClose}
      // Des valeurs retirées servent dans les règles : leur perte se confirme dans la fenêtre,
      // pas depuis la garde.
      guard={{ dirty, save: () => save.mutateAsync(), saveable: losses.length === 0 }}
    >
      <div className="contrat-files-form-grid">
        <label className="field">
          <span className="field-label">{t('contratFilesListKey')}</span>
          <input className="input mono" value={key} disabled={list !== null} autoFocus={list === null} onChange={(e) => setKey(e.target.value.toLowerCase())} />
          <span className="field-hint">{t('contratFilesKeyHelp')}</span>
        </label>
        <label className="field">
          <span className="field-label">{t('contratFilesListName')}</span>
          <input className="input" value={name} autoFocus={list !== null} onChange={(e) => setName(e.target.value)} />
        </label>
      </div>
      <label className="field">
        <span className="field-label">{t('contratFilesListDescription')}</span>
        <textarea className="input" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <div className="stack stack-tight">
        <span className="field-label">{t('contratFilesListValues')}</span>
        {values.length > 0 ? (
          <div className="table-wrap">
            <table className="table contrat-files-table" aria-label={t('contratFilesListValues')}>
              <thead>
                <tr>
                  <th>{t('contratFilesListValue')}</th>
                  <th>{t('contratFilesListValueDescription')}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {values.map((v, rank) => (
                  <tr key={v.id}>
                    <td>
                      <input
                        className="input mono"
                        aria-label={t('contratFilesListValueAt', { rank: rank + 1 })}
                        value={v.value}
                        onChange={(e) => setRow(v.id, { value: e.target.value })}
                      />
                    </td>
                    <td>
                      <input
                        className="input"
                        aria-label={t('contratFilesListValueDescriptionAt', { rank: rank + 1 })}
                        value={v.description}
                        onChange={(e) => setRow(v.id, { description: e.target.value })}
                      />
                    </td>
                    <td>
                      <IconButton
                        icon="remove"
                        label={t('contratFilesRemoveValue', { value: v.value || rank + 1 })}
                        onClick={() => setValues(values.filter((other) => other.id !== v.id))}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted small">{t('contratFilesNoValue')}</p>
        )}
        <div className="row">
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              setValues([...values, { id: nextId, value: '', description: '' }])
              setNextId(nextId + 1)
            }}
          >
            {t('contratFilesAddValue')}
          </button>
        </div>
      </div>
      {losses.length > 0 && confirming ? (
        <div className="contrat-files-losses stack stack-tight" role="alert">
          <span>{t('contratFilesListLossConfirm')}</span>
          <ul>
            {losses.map((loss) => (
              <li key={`${loss.file}·${loss.value}·${loss.column}`}>
                {loss.column
                  ? t('contratFilesListLossCell', {
                      file: loss.file,
                      value: loss.value,
                      column: loss.column,
                      removed: loss.removed.join(', '),
                      count: loss.removed.length,
                    })
                  : t('contratFilesListLossRule', { file: loss.file, value: loss.value })}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </Dialog>
  )
}
