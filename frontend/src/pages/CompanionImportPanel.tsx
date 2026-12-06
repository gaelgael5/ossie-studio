import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { CompanionImportCandidate, CompanionImportProblem } from '../apiClient'
import { errorMessages, translateError } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'

// Import des rôles ou des skills depuis les TOC de la section « Import par URL ». Gael :
// « dans le bloc Roles tu fais un bouton importer. ca appelle tout les fichiers toc et ca
// affiche les roles à l'écran. si un role porte déjà le nom ca le grise, on ne peut pas
// l'importer. tu fait pareil pour les skills ».
//
// Le serveur lit les TOC à l'ouverture du panneau (jamais de cache : on importe ce qui
// est publié maintenant). Chaque entrée choisie est ensuite créée par la route habituelle
// du catalogue, avec ses contrôles et son journal : importer revient à saisir, sans
// recopier. Le texte reste lisible avant import, et n'est jamais rendu en HTML.

export type ImportKind = 'roles' | 'skills'

type Failure = { name: string; error: unknown }

/** Comme la base : un rôle par libellé à la casse et aux espaces près, une skill par nom. */
function nameKey(kind: ImportKind, name: string): string {
  return kind === 'roles' ? name.split(/\s+/).filter(Boolean).join(' ').toLowerCase() : name.trim()
}

function keyOf(candidate: CompanionImportCandidate): string {
  return `${candidate.source_id}/${candidate.entry}`
}

export function CompanionImportPanel({
  kind,
  create,
  onDone,
  onCancel,
}: {
  kind: ImportKind
  /** Crée l'entrée au catalogue (route habituelle des rôles ou des skills). */
  create: (candidate: CompanionImportCandidate) => Promise<unknown>
  /** Fin d'un import : le nombre d'entrées créées et de refus. */
  onDone: (created: number, failed: number) => void | Promise<void>
  onCancel: () => void
}) {
  const { t } = useTranslation()
  const reading = useQuery({
    queryKey: ['companion-import', kind],
    queryFn: () => api.readCompanionImport(kind),
    staleTime: 0,
    gcTime: 0,
    retry: false,
  })
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set())
  const [failures, setFailures] = useState<Failure[]>([])
  const candidates = reading.data?.candidates ?? []
  const selected = candidates.filter((c) => c.importable && chosen.has(keyOf(c)))
  // Deux TOC peuvent proposer le même nom : une seule des deux se coche.
  const chosenNames = new Set(selected.map((c) => nameKey(kind, c.name)))
  const run = useMutation({
    mutationFn: async () => {
      const failed: Failure[] = []
      let created = 0
      // Une par une, dans l'ordre affiché : un refus n'empêche pas les suivantes.
      for (const candidate of selected) {
        try {
          await create(candidate)
          created += 1
        } catch (error) {
          failed.push({ name: candidate.name, error })
        }
      }
      return { created, failed }
    },
    onSuccess: async ({ created, failed }) => {
      setChosen(new Set())
      setFailures(failed)
      await onDone(created, failed.length)
      // Le panneau reste ouvert après un refus : relu, il grise ce qui vient d'être créé.
      if (failed.length > 0) await reading.refetch()
    },
  })
  const toggle = (candidate: CompanionImportCandidate, on: boolean) => {
    const next = new Set(chosen)
    if (on) next.add(keyOf(candidate))
    else next.delete(keyOf(candidate))
    setChosen(next)
  }
  const problem = (p: CompanionImportProblem) => translateError(t, { error: p.code, error_args: { detail: p.detail } })
  const title = t(kind === 'roles' ? 'companionImportRolesTitle' : 'companionImportSkillsTitle')
  const sources = reading.data?.sources ?? []
  return (
    <section className="panel panel-form panel-form-wide stack" role="region" aria-label={title}>
      <div className="panel-head">
        <h3 className="panel-title">{title}</h3>
        <button type="button" className="btn btn-sm" onClick={onCancel}>
          {t('cancel')}
        </button>
      </div>
      <ErrorList messages={reading.error ? errorMessages(t, reading.error) : []} />
      {failures.length > 0 ? (
        <ul role="alert" className="error-list">
          {failures.map((f) => (
            <li key={f.name}>
              {t('companionImportFailed', { name: f.name })} {errorMessages(t, f.error).join(' ')}
            </li>
          ))}
        </ul>
      ) : null}
      {reading.isPending ? <p className="muted">{t('companionImportReading')}</p> : null}
      {reading.data && sources.length === 0 ? <div className="empty-note">{t('companionImportNoSource')}</div> : null}
      {sources.map((source) => {
        const rows = candidates.filter((c) => c.source_id === source.id)
        return (
          <div key={source.id} className="stack-tight" role="group" aria-label={source.url}>
            <div className="muted small">
              <code className="companion-import-url">{source.url}</code> · <code>{source.language}</code>
            </div>
            {source.problem ? (
              <ul role="alert" className="error-list">
                <li>{problem(source.problem)}</li>
              </ul>
            ) : rows.length === 0 ? (
              <div className="empty-note">
                {t(kind === 'roles' ? 'companionImportRolesEmpty' : 'companionImportSkillsEmpty')}
              </div>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th aria-label={t('companionImportColChoose')} />
                      <th>{t(kind === 'roles' ? 'companionRoleLabel' : 'companionSkillName')}</th>
                      <th>{t('companionImportColStatus')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((c) => {
                      const checked = chosen.has(keyOf(c))
                      // Même nom déjà coché dans une autre TOC : grisée elle aussi.
                      const twin = !checked && chosenNames.has(nameKey(kind, c.name))
                      const disabled = !c.importable || twin || run.isPending
                      return (
                        <tr key={keyOf(c)} className={c.importable && !twin ? undefined : 'muted'}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={t('companionImportChoose', { name: c.name })}
                              checked={checked && c.importable}
                              disabled={disabled}
                              onChange={(e) => toggle(c, e.target.checked)}
                            />
                          </td>
                          <td>
                            <strong className={kind === 'skills' ? 'mono' : undefined}>{c.name}</strong>
                            {c.description ? <div className="small">{c.description}</div> : null}
                            {c.instructions ? (
                              <details>
                                <summary className="small">{t('companionImportShow')}</summary>
                                <pre className="raw-json companion-import-text">{c.instructions}</pre>
                              </details>
                            ) : null}
                          </td>
                          <td>
                            {c.problem ? (
                              <span className="small">{problem(c.problem)}</span>
                            ) : c.exists ? (
                              <span className="badge badge-muted">{t('companionImportExists')}</span>
                            ) : c.fields.length > 0 ? (
                              <span className="small">
                                {c.fields.map((code) => t(`fields.${code}`, { defaultValue: code })).join(' ')}
                              </span>
                            ) : twin ? (
                              <span className="badge badge-muted">{t('companionImportTwin')}</span>
                            ) : (
                              <span className="badge badge-ok">{t('companionImportNew')}</span>
                            )}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )
      })}
      {reading.data && candidates.some((c) => c.importable) ? (
        <div className="actions">
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={run.isPending}
            busyText={t('companionImportRunBusy')}
            disabled={selected.length === 0}
            onClick={() => {
              setFailures([])
              run.mutate()
            }}
          >
            {t('companionImportRun', { count: selected.length })}
          </BusyButton>
        </div>
      ) : null}
    </section>
  )
}
