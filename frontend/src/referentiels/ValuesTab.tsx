import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useUnsaved } from './unsaved'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ConditionState, ReferentielProblem } from '../apiClient'
import type { Visibility } from '../propertyGrid/conditions'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import type { RefModel } from './modelRules'
import { constraintAtField, constraintOf, ownChoices, withChoices } from './constraints'
import { type FieldProblems, ValuePanel } from './ValuePanel'
import {
  NOTHING,
  type Pending,
  mergeRows,
  serverRows,
  settled,
  withApplied,
  withMineKept,
  withRemoved,
  withServerTaken,
  withoutSent,
} from './pendingValues'
import { ConflictChoice, ConflictList, valueLabel } from './ConflictChoice'
import { SplitPane } from '../components/SplitPane'
import { CompactValue, type PropertySettings, kindKeyOf } from '../propertyGrid/valueKinds'
import { HelpIcon, helpOf } from '../propertyGrid/HelpIcon'
import { type Schema, enumLabel } from '../propertyGrid/controls'
import {
  type Value,
  compareByKey,
  isSimple,
  kindOf,
  matchesFilter,
  matchesSearch,
  propertiesOf,
} from './valueRules'

// Onglet Valeurs (ticket fbe04555). Les valeurs appliquées s'accumulent jusqu'à
// « Enregistrer », qui écrit la liste complète par la brique « format ».
// Ce qui attend « Enregistrer » est tenu à part de la liste lue (`pendingValues`, ticket
// 24b501cf) : une relecture de l'écran ne l'efface pas, et la table montre toujours la
// liste à jour du serveur, les modifications en attente par-dessus.

export const PAGE_SIZE = 50

interface Panel {
  uid: string | null
  draft: Value
  /** Ce que le serveur disait de la valeur à l'ouverture du panneau (absent : valeur
   *  nouvelle) : appliquée sur une valeur qui a changé depuis, la saisie est signalée. */
  base?: Value
}

export function ValuesTab({
  spaceId,
  branchId,
  name,
  model,
  readOnly,
  onErrorCount,
  initialQuery = '',
  settings,
}: {
  spaceId: string
  branchId: string
  name: string
  model: RefModel
  readOnly: boolean
  onErrorCount: (count: number) => void
  /** La recherche de départ : le lien « Voir dans le référentiel » d'une fiche
   * de cartographie y met la valeur (ticket 43478978). */
  initialQuery?: string
  /** Les réglages d'affichage par propriété (fichier d'extension du modèle, ticket
   *  675c2a5a) : le contrôle réglé choisit le rendu des cellules. */
  settings?: Record<string, PropertySettings>
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const key = Array.isArray(model['x-key']) ? model['x-key'] : []
  // Une liste réglée en affichage par valeur (badges, ticket 6baab99c) tient sur une ligne :
  // elle a sa colonne, au rendu compact.
  const inColumn = ([name, s]: [string, Schema]) => isSimple(s) || kindKeyOf(s, settings?.[name]) === 'affichage'
  const loaded = useQuery({
    queryKey: ['referentielValues', spaceId, branchId, name],
    queryFn: () => api.getReferentielValues(spaceId, branchId, name),
  })
  // Les valeurs du serveur, chacune avec une identité qui ne dépend pas de son rang.
  const server = useMemo(
    () => (loaded.data ? serverRows(loaded.data.values, loaded.data.conditions, key) : []),
    // `key` dérive du modèle, stable tant que le modèle l'est.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [loaded.data, key.join('\u0000')],
  )
  // Ce qui attend « Enregistrer », pour ce référentiel de cette branche : sur une autre
  // lecture, on repart de zéro (avant, la liste lue remplaçait tout).
  const scope = `${spaceId}/${branchId}/${name}`
  const [held, setHeld] = useState<{ scope: string; pending: Pending }>({ scope, pending: NOTHING })
  if (held.scope !== scope) setHeld({ scope, pending: NOTHING })
  const pending = held.scope === scope ? held.pending : NOTHING
  const setPending = (next: Pending) => setHeld({ scope, pending: settled(next, loaded.data?.values) })
  const rows = useMemo(() => mergeRows(server, pending), [server, pending])
  // Ticket f3363062 : un champ contraint par un référentiel se saisit dans une liste de
  // choix (label affiché, clé enregistrée), dans les colonnes comme dans la fiche. Le
  // modèle ainsi enrichi ne sert qu'à l'écran ; c'est le modèle enregistré qui est validé.
  const choices = loaded.data?.choices
  const offered = useMemo(() => {
    // Un référentiel qui se vise lui-même : ses valeurs à l'écran, en attente comprises.
    const own = rows.filter((r) => !r.deleted).map((r) => r.value)
    return choices && name in choices ? { ...choices, [name]: ownChoices(model, own) } : choices
  }, [model, choices, rows, name])
  const entryModelOf = useCallback(
    (kept: Record<string, unknown>[]) =>
      withChoices(model, offered, kept, (value, referentiel) => t('refChoiceAbsent', { value, referentiel })),
    [model, offered, t],
  )
  // Les colonnes : toutes les valeurs lues, pour qu'une valeur gardée absente s'y lise aussi.
  const entryModel = useMemo(() => entryModelOf(loaded.data?.values ?? []), [entryModelOf, loaded.data])
  const referentielTitle = (field: string) => {
    const target = constraintAtField(model, field)
    return target ? (choices?.[target]?.title ?? target) : undefined
  }
  const columns = propertiesOf(entryModel).filter(inColumn)
  const complex = propertiesOf(entryModel).filter((entry) => !inColumn(entry))
  const [panel, setPanel] = useState<Panel | null>(null)
  // La fiche : la seule valeur ouverte telle qu'enregistrée garde ses valeurs absentes dans
  // la liste de choix — le serveur ne les garde que pour elle (rien pour une valeur nouvelle).
  const panelModel = useMemo(() => entryModelOf(panel?.base ? [panel.base] : []), [entryModelOf, panel?.base])
  const [problems, setProblems] = useState<Map<string, FieldProblems>>(new Map())
  // Valeurs absentes de leur référentiel visé mais déjà là (ticket f3363062, critère 5) :
  // signalées sur leur ligne et dans leur fiche, sans bloquer l'enregistrement.
  const [flagged, setFlagged] = useState<Map<string, string[]>>(new Map())
  const [problemCount, setProblemCount] = useState(0)
  const [query, setQuery] = useState(initialQuery)
  const [filterProp, setFilterProp] = useState('')
  const [filterValue, setFilterValue] = useState('')
  const [page, setPage] = useState(0)
  const counter = useRef(0)
  const newUid = () => {
    counter.current += 1
    return `n${counter.current}`
  }
  // La visibilité de la valeur ouverte, reprise par sa ligne quand elle est appliquée.
  const panelVisibility = useRef<ConditionState | undefined>(undefined)
  const onVisibility = useCallback((v: Visibility) => {
    panelVisibility.current = { cachees: v.hidden, erreurs: v.errors }
  }, [])

  // La liste vérifiée : les valeurs non supprimées, la valeur ouverte à sa place.
  const checked = useMemo(() => {
    const list: { uid: string; value: Value }[] = []
    for (const row of rows) {
      if (row.deleted) continue
      list.push({ uid: row.uid, value: panel && panel.uid === row.uid ? panel.draft : row.value })
    }
    if (panel && panel.uid === null) list.push({ uid: 'new', value: panel.draft })
    return list
  }, [rows, panel])

  const dirty = rows.some((r) => r.modified || r.deleted || r.origin === null)
  // Décision de Gael, ticket 24b501cf : tant qu'une valeur en conflit n'est pas tranchée
  // (sa version ou celle du serveur), rien ne s'enregistre — ni le bouton, ni la garde de
  // sortie (« Enregistrer et quitter »), ni Ctrl+S.
  const conflicts = rows.filter((r) => r.elsewhere).length

  useEffect(() => {
    if (!loaded.data) return
    const handle = setTimeout(() => {
      api
        .verifyReferentielValues(spaceId, branchId, name, checked.map((c) => c.value))
        .then((result) => {
          const byRow = new Map<string, FieldProblems>()
          let count = 0
          for (const p of result.problems as ReferentielProblem[]) {
            const target = p.index !== undefined ? checked[p.index] : undefined
            if (!target) continue
            const fields = byRow.get(target.uid) ?? new Map<string, string[]>()
            // Une clé en double se montre sur les champs de la clé.
            const where = p.code === 'key_duplicate' ? key : [p.field ?? '']
            for (const field of where) fields.set(field, [...(fields.get(field) ?? []), p.code])
            byRow.set(target.uid, fields)
            if (target.uid !== 'new') count += 1
          }
          setProblems(byRow)
          setProblemCount(count)
          const kept = new Map<string, string[]>()
          for (const p of (result.warnings ?? []) as ReferentielProblem[]) {
            const target = p.index !== undefined ? checked[p.index] : undefined
            if (!target) continue
            kept.set(target.uid, [...(kept.get(target.uid) ?? []), t('refValueFlagged', { field: p.field ?? '', detail: p.detail })])
          }
          setFlagged(kept)
        })
        .catch(() => undefined)
    }, 300)
    return () => clearTimeout(handle)
    // `key` dérive du modèle, stable tant que le modèle l'est.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [checked, loaded.data, spaceId, branchId, name])

  useEffect(() => {
    onErrorCount(problemCount)
  }, [problemCount, onErrorCount])

  const save = useMutation({
    mutationFn: async () => {
      // Ce qui attend au départ : la liste envoyée en est faite. Bug C13 : la saisie reste
      // possible pendant l'envoi ; ce qui est appliqué entre-temps n'est pas dans l'envoi.
      const sent = pending
      await api.saveReferentielValues(
        spaceId,
        branchId,
        name,
        rows.filter((r) => !r.deleted).map((r) => r.value),
      )
      return sent
    },
    onSuccess: async (sent) => {
      await Promise.all(
        ['referentielValues', 'referentiel', 'referentiels', 'draft', 'draftChanges'].map((k) =>
          queryClient.invalidateQueries({ queryKey: [k] }),
        ),
      )
      // Relecture en échec : la liste affichée n'a pas ce qui vient d'être enregistré. Ce
      // qui attendait reste montré (l'erreur de lecture est affichée), plutôt que de
      // sembler perdu ; enregistrer de nouveau renvoie la même liste.
      if (queryClient.getQueryState(['referentielValues', spaceId, branchId, name])?.status !== 'success') return
      // La liste relue porte ce qui vient d'être enregistré : cela n'attend plus. Retiré sans
      // attente et rendu tout de suite (`flushSync`) : la table ne doit jamais montrer la
      // liste relue ET les ajouts encore en attente, chaque valeur ajoutée en double (test
      // « à aucun moment montrée deux fois »). Sous jsdom l'ordre des rendus suffit déjà ;
      // `flushSync` est gardé pour ne pas dépendre de cet ordre dans un navigateur.
      // Bug C13 : seul ce qui est parti cesse d'attendre ; ce qui a été appliqué pendant
      // l'envoi reste, et « Enregistrer » reste actif pour l'envoyer.
      const reread = queryClient.getQueryData<{ values: Value[]; conditions?: ConditionState[] }>([
        'referentielValues',
        spaceId,
        branchId,
        name,
      ])
      const values = reread?.values ?? []
      const rereadRows = serverRows(values, reread?.conditions, key)
      flushSync(() =>
        setHeld((held) =>
          held.scope === scope ? { scope, pending: withoutSent(held.pending, sent, rereadRows, values, newUid) } : held,
        ),
      )
    },
  })
  useUnsaved(
    'values',
    { label: t('refTab_values'), dirty: !readOnly && dirty, saveable: problemCount === 0 && panel === null && conflicts === 0 },
    () => save.mutateAsync(),
  )

  const visible = useMemo(() => {
    const filtered = rows.filter(
      (r) =>
        matchesSearch(r.value, columns.map(([c]) => c), query) &&
        matchesFilter(r.value, filterProp, filterValue),
    )
    return [...filtered].sort((a, b) => compareByKey(a.value, b.value, key))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, query, filterProp, filterValue])
  const pages = Math.max(1, Math.ceil(visible.length / PAGE_SIZE))
  const current = Math.min(page, pages - 1)
  const shownRows = visible.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE)

  // La ligne de la valeur ouverte. Absente : la valeur a été supprimée ailleurs, ou
  // remplacée (référentiel sans clé) ; la saisie n'a plus où s'appliquer, et surtout pas
  // sur la valeur qui a pris son rang — le panneau le dit et passe en lecture.
  const opened = panel && panel.uid !== null ? rows.find((r) => r.uid === panel.uid) : undefined
  const gone = panel !== null && panel.uid !== null && opened === undefined
  const apply = () => {
    if (!panel) return
    const next = withApplied(pending, server, panel, panel.draft, panelVisibility.current, newUid)
    if (!next) return
    setPending(next)
    setPanel(null)
  }
  const remove = () => {
    if (!panel) return
    setPending(withRemoved(pending, server, panel))
    setPanel(null)
  }
  const open = (uid: string, value: Value) => setPanel({ uid, draft: value, base: server.find((r) => r.uid === uid)?.value })
  // La liste a changé ailleurs depuis la première modification en attente ; parmi elles,
  // celles qui touchent une valeur elle-même changée ailleurs.
  const changedElsewhere = pending.since !== undefined && loaded.data !== undefined && loaded.data.values !== pending.since
  const keepMine = (uid: string) => setPending(withMineKept(pending, server, uid, newUid))
  const takeServer = (uid: string) => {
    setPending(withServerTaken(pending, uid))
    // La saisie ouverte sur cette valeur est abandonnée avec le reste de sa version.
    if (panel?.uid === uid) setPanel(null)
  }
  const summary = (value: unknown, kind: string) => {
    if (kind === 'array') {
      const n = Array.isArray(value) ? value.length : 0
      return n === 0 ? t('refSummaryNone') : t('refSummaryItems', { count: n })
    }
    return value && typeof value === 'object' && Object.keys(value).length > 0 ? t('refSummaryObject') : t('refSummaryNone')
  }
  const changes = rows.filter((r) => r.modified || r.deleted || r.origin === null).length

  const table =
    rows.length > 0 ? (
      <div className="panel table-wrap">
        <table className="table">
          <thead>
            <tr>
              {/* L'aide d'une propriété (ticket 77e13556) : ⓘ à côté du titre de la colonne. */}
              {columns.map(([c, s]) => (
                <th key={c}>
                  <ColumnTitle name={c} schema={s} /> {key.includes(c) ? <span className="badge">{t('refKeyBadge')}</span> : null}
                </th>
              ))}
              {complex.map(([c, s]) => (
                <th key={c}>
                  <ColumnTitle name={c} schema={s} />
                </th>
              ))}
              <th />
            </tr>
          </thead>
          <tbody>
            {shownRows.map((row) => {
              const errors = problems.get(row.uid)
              return (
                <tr
                  key={row.uid}
                  className={`row-clickable${row.deleted ? ' row-deleted' : ''}${errors ? ' row-error' : ''}`}
                  onClick={() => !row.deleted && open(row.uid, row.value)}
                >
                  {/* Rendu compact du genre de la valeur (registre des rendus, ticket 5b64404c). */}
                  {/* Une propriété cachée par sa condition sur cette ligne : cellule vide
                      (ticket b808461a) ; la colonne reste. */}
                  {columns.map(([c, s]) => (
                    <td key={c} className={errors?.has(c) ? 'cell-error' : undefined}>
                      {row.conditions?.cachees.includes(c) ? null : (
                        // Ticket f3363062 (décision 3 de l'epic, « le label s'affiche partout ») :
                        // un champ contraint montre le label de la valeur visée ; le rendu
                        // compact commun des énumérations montre la valeur brute.
                        constraintOf(s) ? (
                          <>{row.value[c] === undefined || row.value[c] === null ? '' : enumLabel(s, row.value[c])}</>
                        ) : (
                          <CompactValue schema={s} value={row.value[c]} settings={settings?.[c]} record={row.value} />
                        )
                      )}
                    </td>
                  ))}
                  {complex.map(([c, s]) => (
                    <td key={c} className="muted">
                      {row.conditions?.cachees.includes(c) ? null : summary(row.value[c], kindOf(s))}
                    </td>
                  ))}
                  <td>
                    {row.origin === null ? <span className="badge badge-warn">{t('refRowNew')}</span> : null}
                    {row.modified && row.origin !== null ? <span className="badge badge-warn">{t('refRowModified')}</span> : null}
                    {row.deleted ? <span className="badge badge-muted">{t('refRowDeleted')}</span> : null}
                    {row.elsewhere === 'changed' ? <span className="badge badge-danger">{t('refRowChangedElsewhere')}</span> : null}
                    {row.elsewhere === 'removed' ? <span className="badge badge-danger">{t('refRowRemovedElsewhere')}</span> : null}
                    {row.elsewhere && !readOnly ? (
                      <ConflictChoice onKeepMine={() => keepMine(row.uid)} onTakeServer={() => takeServer(row.uid)} />
                    ) : null}
                    {errors ? <span className="badge badge-danger">{t('refRowError')}</span> : null}
                    {flagged.has(row.uid) ? (
                      <span className="badge badge-warn" title={flagged.get(row.uid)?.join('\n')}>
                        {t('refRowFlagged')}
                      </span>
                    ) : null}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    ) : null
  return (
    <div className="stack">
      <ErrorList messages={loaded.error ? errorMessages(t, loaded.error) : save.error ? errorMessages(t, save.error) : []} />
      <div className="row ref-values-tools">
        <input
          className="input"
          type="search"
          aria-label={t('refValuesSearch')}
          placeholder={t('refValuesSearch')}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setPage(0)
          }}
        />
        <select className="input" aria-label={t('refValuesFilterProp')} value={filterProp} onChange={(e) => setFilterProp(e.target.value)}>
          <option value="">{t('refValuesAll')}</option>
          {columns.map(([c]) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        {filterProp ? (
          <input
            className="input"
            aria-label={t('refValuesFilterValue')}
            value={filterValue}
            onChange={(e) => {
              setFilterValue(e.target.value)
              setPage(0)
            }}
          />
        ) : null}
        {!readOnly ? (
          <button type="button" className="btn btn-primary" onClick={() => setPanel({ uid: null, draft: {} })}>
            {t('refValuesAdd')}
          </button>
        ) : null}
      </div>
      {changes > 0 ? (
        <p className="empty-note" role="status">
          {t('refValuesUnsaved', { count: changes })}
        </p>
      ) : null}
      {/* L'écran dit que la liste a changé ailleurs pendant la saisie (ticket 24b501cf) : rien
          n'est perdu d'un côté ni de l'autre. Chaque conflit y est nommé avec son choix
          (décision de Gael) : sa ligne peut être sur une autre page, ou masquée par la
          recherche, et « Enregistrer » attend quand même ce choix. */}
      {changedElsewhere || gone || conflicts > 0 ? (
        <div className={`empty-note${gone || conflicts > 0 ? ' text-danger' : ''}`} role="alert">
          {[
            gone ? t('refValueGone') : '',
            changedElsewhere ? t('refValuesChangedElsewhere') : '',
            conflicts > 0 ? t('refValuesConflicts', { count: conflicts }) : '',
          ]
            .filter(Boolean)
            .join(' ')}
          {!readOnly ? (
            <ConflictList
              rows={rows.filter((r) => r.elsewhere)}
              labelOf={(value) => valueLabel(value, key, columns.map(([c]) => c))}
              onKeepMine={keepMine}
              onTakeServer={takeServer}
            />
          ) : null}
        </div>
      ) : null}
      {loaded.isLoading ? <p className="muted">{t('loading')}</p> : null}
      {loaded.data && rows.length === 0 ? <p className="empty-note">{t('refValuesEmpty')}</p> : null}
      {/* Barre de séparation entre la table et la valeur ouverte (ticket f74c8e74). */}
      {panel ? (
        <SplitPane
          id="ref-values"
          defaultRatio={0.54}
          left={table}
          right={
            <ValuePanel
              key={panel.uid ?? 'new'}
              model={panelModel}
              draft={panel.draft}
              // Changée ailleurs : le trait « modifiée » se lit contre la version du serveur.
              saved={(opened?.elsewhere === 'changed' ? server.find((r) => r.uid === panel.uid)?.value : opened?.value) ?? {}}
              isNew={panel.uid === null || opened?.origin === null}
              readOnly={readOnly || gone}
              problems={problems.get(panel.uid ?? 'new') ?? new Map()}
              onChange={(draft) => setPanel((p) => (p ? { ...p, draft } : p))}
              onApply={apply}
              onCancel={() => setPanel(null)}
              onDelete={remove}
              settings={settings}
              conditions={opened?.conditions ?? null}
              onVisibility={onVisibility}
              warnings={flagged.get(panel.uid ?? 'new')}
              referentielTitle={referentielTitle}
            />
          }
        />
      ) : (
        <div className="ref-values-layout">
          {table}
        </div>
      )}
      {pages > 1 ? (
        <div className="row">
          <button type="button" className="btn btn-sm" disabled={current === 0} onClick={() => setPage(current - 1)}>
            {t('refValuesPrev')}
          </button>
          <span className="muted">{t('refValuesPage', { page: current + 1, pages, count: visible.length })}</span>
          <button type="button" className="btn btn-sm" disabled={current >= pages - 1} onClick={() => setPage(current + 1)}>
            {t('refValuesNext')}
          </button>
        </div>
      ) : null}
      {!readOnly ? (
        <div className="row">
          <button
            type="button"
            className="btn"
            disabled={!dirty}
            onClick={() => {
              setPending(NOTHING)
              setPanel(null)
            }}
          >
            {t('refValuesCancelAll')}
          </button>
          <BusyButton
            type="button"
            className="btn btn-primary"
            busy={save.isPending}
            busyText={t('refValuesSaveBusy')}
            disabled={!dirty || problemCount > 0 || panel !== null || conflicts > 0}
            onClick={() => save.mutate()}
          >
            {t('refValuesSave')}
          </BusyButton>
        </div>
      ) : null}
    </div>
  )
}

/** Le titre d'une colonne : le nom de la propriété, et son aide en ⓘ s'il y en a une. */
function ColumnTitle({ name, schema }: { name: string; schema: Schema }) {
  const help = helpOf(schema)
  if (!help) return <>{name}</>
  return (
    <span className="th-with-help">
      {name}
      <HelpIcon name={name} text={help} />
    </span>
  )
}
