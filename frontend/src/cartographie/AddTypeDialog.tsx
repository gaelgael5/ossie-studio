import { useDeferredValue, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ArchimateTypeInfo, CartoCatalog, CartoDetails } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { LabelSlugFields, useLabelSlug } from '../components/LabelSlugFields'
import type { LabelSlug } from '../components/LabelSlugFields'
import { asciiLower } from '../slug'
import { ArchimateIcon } from './ArchimateIcon'
import { IconButton } from '../components/IconButton'
import type { FileProblem } from './problemLine'
import type { TypeTrigramHolder } from './trigram'
import { TypeTrigramField, typeTrigramBlocks } from './TypeTrigramField'

// Fenêtre « Ajouter un type » (ticket e7521e80, maquette validée par Gael) : à
// gauche, les types ArchiMate 3.2 par couche, puis libellé et slug ; à droite, ce
// que l'on obtient (définition, structure de données, relations permises, fichier).
// Nom par défaut : choisir un type ArchiMate remplit le libellé avec son nom tant
// que la personne n'a rien saisi ; une fois saisi, il n'est plus écrasé.
// Document de détail (`x-details`, tickets 2b16e67b et 53812186) : proposé seulement pour
// un type ArchiMate qui en permet (le catalogue le dit : Processus métier → BPMN ou DMN,
// Interaction métier ou applicative → Séquence), le premier par défaut, figé à la création.
// Trigramme (`x-trigram`, ticket 68e9dbd1, Gael 10/12/2026) : obligatoire, unique parmi les
// types ; l’ajout reste grisé tant qu’il manque, est mal formé ou déjà pris par un type connu.

interface Props {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  /** Les types déjà présents : un slug ou un trigramme pris est refusé avant l'envoi. */
  types: TypeTrigramHolder[]
  onClose: () => void
}

export function AddTypeDialog({ spaceId, branchId, catalog, types, onClose }: Props) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const pair = useLabelSlug()
  const [typed, setTyped] = useState(false)
  const [detailChoice, setDetailChoice] = useState<CartoDetails>('')
  const [trigram, setTrigram] = useState('')
  // La description du type (Gael, 13/12/2026), facultative, modifiable ensuite dans son Résumé.
  const [description, setDescription] = useState('')
  // Ce que la personne saisit dans le libellé « l'emporte » sur le nom par défaut.
  const fields: LabelSlug = {
    ...pair,
    setLabel: (value) => {
      setTyped(value.trim() !== '')
      pair.setLabel(value)
    },
  }
  const byName = useMemo(() => new Map(catalog.types.map((ty) => [ty.name, ty])), [catalog])
  const info = selected ? byName.get(selected) : undefined
  const choose = (ty: ArchimateTypeInfo) => {
    setSelected(ty.name)
    setDetailChoice(ty.details?.[0] ?? '')
    if (!typed) pair.setLabel(ty.label)
  }
  const detailChoices: CartoDetails[] = info?.details?.length ? ['', ...info.details] : []
  const details: CartoDetails = detailChoices.length ? detailChoice : ''
  const label = pair.label.trim()
  const slug = pair.finalSlug
  const slugTaken = slug !== '' && types.some((ty) => ty.slug === slug)
  const ready = Boolean(info && label && slug && !slugTaken && !typeTrigramBlocks(trigram, types, null))
  const create = useMutation({
    mutationFn: () =>
      api.createCartoType(spaceId, branchId, {
        label,
        slug,
        archimate: selected ?? '',
        trigram,
        ...(details ? { details } : {}),
        ...(description.trim() ? { description: description.trim() } : {}),
      }),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ['carto-types'] })
      await queryClient.invalidateQueries({ queryKey: ['draft'] })
      onClose()
    },
  })
  const problems: FileProblem[] =
    create.error instanceof ApiRequestError && Array.isArray(create.error.body.error_args?.problems)
      ? (create.error.body.error_args.problems as FileProblem[])
      : []
  return (
    <div role="dialog" aria-label={t('cartoAddTitle')} className="dialog-backdrop">
      <form
        className="panel dialog-panel dialog-wide stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (ready) create.mutate()
        }}
      >
        <div className="row dialog-head">
          <h2>{t('cartoAddTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <ErrorList messages={create.error ? errorMessages(t, create.error) : []} />
        <div className="carto-add">
          <div className="stack carto-add-left">
            <label className="field-label" htmlFor="carto-add-search">
              {t('cartoArchimateType')}
            </label>
            <input
              id="carto-add-search"
              type="search"
              className="input"
              placeholder={t('cartoSearchType')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <TypeList catalog={catalog} search={search} selected={selected} onChoose={choose} />
            <div className="form-grid">
              <LabelSlugFields idPrefix="carto-add" state={fields} labelText={t('fieldLabel')} slugText={t('fieldSlug')} />
            </div>
            <TypeTrigramField id="carto-add-trigram" value={trigram} onChange={setTrigram} types={types} ownSlug={null} problems={problems} />
            <div className="field">
              <label className="field-label" htmlFor="carto-add-description">
                {t('cartoTypeDescription')}
              </label>
              <textarea
                id="carto-add-description"
                className="input"
                rows={2}
                value={description}
                placeholder={t('cartoTypeDescriptionPlaceholder')}
                onChange={(e) => setDescription(e.target.value)}
              />
            </div>
            {detailChoices.length ? (
              <div className="field">
                <label className="field-label" htmlFor="carto-add-details">
                  {t('cartoDetailsLabel')}
                </label>
                <select
                  id="carto-add-details"
                  className="input"
                  value={detailChoice}
                  onChange={(e) => setDetailChoice(e.target.value as CartoDetails)}
                >
                  {detailChoices.map((d) => (
                    <option key={d} value={d}>
                      {t(`cartoDetails_${d || 'none'}`)}
                    </option>
                  ))}
                </select>
                <p className="field-hint">{t('cartoDetailsHint')}</p>
              </div>
            ) : null}
            {slugTaken ? <p className="field-error">{t('cartoSlugTaken')}</p> : null}
            <p className="field-hint">{t('cartoSlugFixed')}</p>
          </div>
          <div className="panel carto-add-right">
            {info ? (
              <TypeDetails
                spaceId={spaceId}
                branchId={branchId}
                catalog={catalog}
                info={info}
                label={label}
                slug={slug}
                details={details}
                trigram={trigram}
              />
            ) : (
              <p className="empty-note">{t('cartoChooseType')}</p>
            )}
          </div>
        </div>
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={create.isPending}
            busyText={t('cartoAddBusy')}
            disabled={!ready}
          >
            {t('cartoAddSubmit')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}

function TypeList({
  catalog,
  search,
  selected,
  onChoose,
}: {
  catalog: CartoCatalog
  search: string
  selected: string | null
  onChoose: (ty: ArchimateTypeInfo) => void
}) {
  const { t } = useTranslation()
  const needle = asciiLower(search.trim())
  const match = (ty: ArchimateTypeInfo) => !needle || asciiLower(`${ty.label} ${ty.name}`).includes(needle)
  const groups = [
    ...catalog.layers.map((layer) => ({
      key: layer.key,
      label: layer.label,
      types: catalog.types.filter((ty) => ty.kind === 'element' && ty.layer === layer.key && match(ty)),
    })),
    {
      key: 'relation',
      label: t('cartoLayerRelations'),
      types: catalog.types.filter((ty) => ty.kind === 'relation' && match(ty)),
    },
  ].filter((g) => g.types.length > 0)
  if (groups.length === 0) return <p className="empty-note carto-type-list">{t('cartoNoMatch')}</p>
  return (
    <div className="carto-type-list" aria-label={t('cartoArchimateType')}>
      {groups.map((g) => (
        <div key={g.key} role="group" aria-label={g.label}>
          <div className="carto-type-group">{g.label}</div>
          {g.types.map((ty) => (
            <button
              key={ty.name}
              type="button"
              className={`carto-type-item${ty.name === selected ? ' active' : ''}`}
              aria-pressed={ty.name === selected}
              onClick={() => onChoose(ty)}
            >
              <ArchimateIcon svg={ty.icon} />
              {ty.label}
            </button>
          ))}
        </div>
      ))}
    </div>
  )
}

function TypeDetails({
  spaceId,
  branchId,
  catalog,
  info,
  label,
  slug,
  details,
  trigram,
}: {
  spaceId: string
  branchId: string
  catalog: CartoCatalog
  info: ArchimateTypeInfo
  label: string
  slug: string
  details: CartoDetails
  trigram: string
}) {
  const { t } = useTranslation()
  const relationLabels = new Map(catalog.types.filter((ty) => ty.kind === 'relation').map((ty) => [ty.name, ty.label]))
  // Le fichier exact vient du serveur (même écrivain que l'ajout) ; à la frappe,
  // la demande suit la saisie sans la précéder.
  const request = useDeferredValue({ label, slug, archimate: info.name, trigram, ...(details ? { details } : {}) })
  const preview = useQuery({
    queryKey: ['carto-type-preview', spaceId, branchId, request],
    queryFn: () => api.previewCartoType(spaceId, branchId, request),
    enabled: Boolean(request.label && request.slug),
    retry: false,
  })
  return (
    <div className="stack">
      <div className="carto-detail-head">
        <ArchimateIcon svg={info.icon} className="archimate-icon-lg" />
        <strong>{info.label}</strong>
        <span className="pill">{info.name}</span>
      </div>
      <p className="muted">{info.definition}</p>
      <h3 className="carto-detail-title">{t('cartoStructure')}</h3>
      <table className="table">
        <thead>
          <tr>
            <th>{t('cartoColProperty')}</th>
            <th>{t('cartoColType')}</th>
            <th>{t('cartoColRequired')}</th>
            <th>{t('cartoColRole')}</th>
          </tr>
        </thead>
        <tbody>
          {catalog.base.map((b) => (
            <tr key={b.name}>
              <td className="mono">{b.name}</td>
              <td>
                <span className="pill">{b.type}</span>
              </td>
              <td>{b.required ? t('cartoRequiredYes') : ''}</td>
              <td>{t(`cartoBaseRole_${b.name}`)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3 className="carto-detail-title">{t('cartoOwnProps')}</h3>
      {info.attributes.length === 0 ? (
        <p className="muted">{t('cartoOwnNone', { type: info.label })}</p>
      ) : (
        <table className="table">
          <tbody>
            {info.attributes.map((a) => (
              <tr key={a.name}>
                <td className="mono">{a.name}</td>
                <td>
                  <span className="pill">{a.type}</span>
                </td>
                <td>{a.label}</td>
                <td>
                  {a.values.map((v) => v.label).join(', ')}
                  {a.unset ? <span className="muted">{` (${t('cartoUnset', { label: a.unset })})`}</span> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <h3 className="carto-detail-title">{t('cartoRelations')}</h3>
      <div className="carto-chips">
        {info.relations.map((r) => (
          <span key={r} className="pill">
            {relationLabels.get(r) ?? r}
          </span>
        ))}
      </div>
      <h3 className="carto-detail-title">
        {t('cartoFileCreated')}
        {preview.data ? <span className="mono">{` · ${preview.data.path}`}</span> : null}
      </h3>
      {preview.data ? <pre className="carto-file">{preview.data.yaml}</pre> : null}
    </div>
  )
}
