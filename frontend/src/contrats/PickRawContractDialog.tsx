import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail, RawContractItem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { IconButton } from '../components/IconButton'

// « Choisir dans les raws » (Gael, 02/12/2026 : « quand je rentre dans un contrat je
// peux déjà télécharger un contrat, mais je veux pouvoir le sélectionner dans les
// raws »). Même geste que « Exposer… » depuis l'explorateur raw (ticket 072448de) : une
// version qui renvoie au contrat collecté (source + chemin d'origine), rien n'est copié.
// La recherche est la recherche plein texte de l'explorateur raw (chaque mot, sans casse
// ni accents) : seuls les contrats du format de la fiche sont proposés.

const MIN_CHARS = 2
const DEBOUNCE_MS = 300
const INVALIDATED = ['contrats', 'contrat', 'contrat-version', 'contrat-exposures', 'draft', 'draftChanges']

export function PickRawContractDialog({
  spaceId,
  branchId,
  contract,
  onClose,
  onDone,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  onClose: () => void
  onDone: (version: string) => void
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [typed, setTyped] = useState('')
  const [query, setQuery] = useState('')
  const [picked, setPicked] = useState<RawContractItem | null>(null)
  const [version, setVersion] = useState<string | null>(null)
  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(typed.trim()), DEBOUNCE_MS)
    return () => window.clearTimeout(timer)
  }, [typed])
  const results = useQuery({
    queryKey: ['contrat-raw-pick', spaceId, branchId, contract.format, query],
    queryFn: () =>
      api.searchRawExplorer(spaceId, branchId, {
        mode: 'origin',
        sources: [],
        path: '',
        q: query,
        tag: '',
        visibilities: [],
        kind: '',
        badge: '',
        changed: false,
        hideExcluded: false,
        family: contract.format,
      }),
    enabled: query.length >= MIN_CHARS,
    placeholderData: (previous) => previous,
  })
  // Un contrat reconstruit depuis le code (ticket 4896fcb6) n'est pas un contrat déposé :
  // il décrit ce que le code déclare, il ne s'expose pas comme une version.
  const found =
    query.length >= MIN_CHARS ? (results.data?.contracts ?? []).filter((c) => c.origin !== 'code') : []
  const proposed = useQuery({
    queryKey: ['contrat-exposed-name', spaceId, branchId, contract.key, picked?.in_source, picked?.source],
    queryFn: () =>
      api.suggestExposedVersionName(spaceId, branchId, contract.key, picked!.in_source ?? '', picked!.source),
    enabled: picked !== null,
  })
  const shownVersion = version ?? proposed.data?.name ?? ''
  const taken = contract.versions.some((v) => v.name === shownVersion.trim())
  const expose = useMutation({
    mutationFn: () =>
      api.exposeContratVersion(spaceId, branchId, {
        key: contract.key,
        name: '',
        create: false,
        version: shownVersion.trim(),
        source: picked!.in_source ?? '',
        path: picked!.source,
      }),
    onSuccess: async () => {
      await Promise.all(INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
      onDone(shownVersion.trim())
    },
  })
  return (
    <div className="modal-backdrop">
      <form
        role="dialog"
        aria-modal="true"
        aria-label={t('contratPickRawTitle')}
        className="panel modal-panel stack"
        onSubmit={(e) => {
          e.preventDefault()
          if (picked && shownVersion.trim() && !taken) expose.mutate()
        }}
      >
        <div className="row modal-head">
          <h2>{t('contratPickRawTitle')}</h2>
          <IconButton icon="close" label={t('close')} onClick={onClose} />
        </div>
        <p className="muted small">{t('contratPickRawIntro', { format: t(`contratFormatLabel.${contract.format}`) })}</p>
        <input
          type="search"
          className="input"
          aria-label={t('contratPickRawSearch')}
          placeholder={t('contratPickRawSearch')}
          value={typed}
          autoFocus
          onChange={(e) => setTyped(e.target.value)}
        />
        <ErrorList messages={results.error ? errorMessages(t, results.error) : []} />
        {query.length < MIN_CHARS ? (
          <p className="muted small">{t('contratPickRawHint', { count: MIN_CHARS })}</p>
        ) : results.isFetching && !results.data ? (
          <p className="muted small">
            <span className="spinner" aria-hidden="true" /> {t('loading')}
          </p>
        ) : found.length === 0 ? (
          <p className="muted small">{t('contratPickRawNone')}</p>
        ) : (
          <ul className="contrat-raw-pick" role="listbox" aria-label={t('contratPickRawResults')}>
            {found.map((c) => {
              const selected = picked?.source === c.source && picked?.in_source === c.in_source
              return (
                <li key={`${c.in_source}/${c.source}`}>
                  <button
                    type="button"
                    role="option"
                    aria-selected={selected}
                    className={`contrat-raw-pick-item${selected ? ' active' : ''}`}
                    onClick={() => {
                      setPicked(c)
                      setVersion(null)
                    }}
                  >
                    <strong>{[c.title, c.version].filter(Boolean).join(' · ') || c.source}</strong>
                    <span className="mono small">{c.source}</span>
                    <span className="muted small">
                      {t('contratPickRawFrom', { source: c.in_source, count: c.operations ?? 0 })}
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        )}
        {picked ? (
          <label className="field">
            <span>{t('contratVersionName')}</span>
            <input
              className="input mono"
              aria-label={t('contratVersionName')}
              value={shownVersion}
              onChange={(e) => setVersion(e.target.value.toLowerCase())}
            />
            {taken ? (
              <span className="text-danger small">{t('contratPickRawTaken', { name: shownVersion.trim() })}</span>
            ) : (
              <span className="muted small">{t('contratVersionNameHelp')}</span>
            )}
          </label>
        ) : null}
        <ErrorList messages={expose.error ? errorMessages(t, expose.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton
            type="submit"
            className="btn btn-primary"
            busy={expose.isPending}
            busyText={t('contratSaving')}
            disabled={!picked || !shownVersion.trim() || taken}
          >
            {t('contratPickRawConfirm')}
          </BusyButton>
        </div>
      </form>
    </div>
  )
}
