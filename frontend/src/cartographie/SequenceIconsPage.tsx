import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api } from '../apiClient'
import type { CartoProblem, SequenceIcon, SequenceIconsAnswer } from '../apiClient'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { NoBranchNote } from '../components/NoBranchNote'
import { Dialog } from '../contrats/FilesDialogs'
import { errorMessages } from '../errors'
import { useSpaceCapabilities } from '../spaceCapabilities'
import { asciiLower } from '../slug'
import { useWorkspace } from '../workspace'
import { SEQUENCES_TAB_PATH } from './SequencesTab'
import { SequenceGapField } from './SequenceGap'
import { iconNameFromFile, sequenceIconsKey, SequenceIconPreview, useSequenceIcons } from './sequenceIcons'

// Écran « Icônes des séquences » (feature 2299a04a, epic 35d47731). Gael, 02/12/2026 : « il
// faut que le système soit ouvert pour qu'on puisse intégrer le SVG que l'on veut ». Le
// catalogue réunit le jeu de base d'Ossie et les SVG de l'espace (enabler 45ff9e2d) ; ici on
// ajoute, remplace et retire ceux de l'espace, dans le brouillon de la personne. Placé sous
// l'onglet Séquences, d'où on y vient, plutôt que dans un écran de réglages : c'est là qu'on
// se sert des icônes. Lire demande « Cartographie : lire » ; sans « Cartographie : modifier »,
// l'écran se consulte, sans aucun bouton d'écriture (critère 6).
// L'écart entre participants de l'espace (feature 150a1bcb) se règle aussi ici, en tête :
// l'écran devient la personnalisation des séquences, comme celle des diagrammes DMN.

export function SequenceIconsPage() {
  const { t } = useTranslation()
  const ws = useWorkspace()
  if (!ws.spaceId || !ws.branchId) {
    return <main>{ws.spaceId ? <NoBranchNote spaceId={ws.spaceId} /> : <div className="empty-note">{t('noSpaceYet')}</div>}</main>
  }
  return <IconsScreen spaceId={ws.spaceId} branchId={ws.branchId} />
}

/** Ce qui se relit quand le catalogue ou l'écart de l'espace change : les vignettes (liste des
 *  séquences), le contenu donné à l'éditeur, et le brouillon. */
const SEQUENCE_DRAWING_INVALIDATED = ['carto-sequences', 'carto-sequence-contenu', 'draft', 'draftChanges']

type Editing = { mode: 'add' } | { mode: 'replace'; icon: SequenceIcon }

/** L'écart entre participants de l'espace : vide, 42 (le dessin d'avant l'epic). Une séquence
 *  qui a sa propre valeur la garde. Écrit dans le brouillon dès la sortie du champ. */
function SpaceGap({ spaceId, branchId, canWrite }: { spaceId: string; branchId: string; canWrite: boolean }) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const key = ['sequence-settings', spaceId, branchId]
  const settings = useQuery({ queryKey: key, queryFn: () => api.getSequenceSettings(spaceId, branchId) })
  const save = useMutation({
    mutationFn: (value: number | null) => api.saveSequenceSettings(spaceId, branchId, value),
    onSuccess: async (answer) => {
      queryClient.setQueryData(key, answer)
      // Les vignettes et les séquences ouvertes ensuite prennent le nouvel écart.
      await Promise.all(
        SEQUENCE_DRAWING_INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })),
      )
    },
  })
  const data = settings.data
  return (
    <section className="panel carto-section stack" aria-label={t('sequenceGapTitle')}>
      <h2 className="carto-detail-title">{t('sequenceGapTitle')}</h2>
      <ErrorList messages={[settings.error, save.error].flatMap((e) => (e ? errorMessages(t, e) : []))} />
      {data ? (
        <>
          <SequenceGapField
            value={data.participant_gap}
            placeholder={data.default}
            max={data.max}
            readOnly={!canWrite}
            disabled={save.isPending}
            hint={t('sequenceGapHint', { value: data.default })}
            onChange={(value) => save.mutate(value)}
          />
          {data.problems.length > 0 ? (
            <ul className="carto-problems">
              {data.problems.map((p) => (
                <li key={`${p.code}-${p.detail}`}>{t(`cartoProblem_${p.code}`, { detail: p.detail, defaultValue: p.code })}</li>
              ))}
            </ul>
          ) : null}
        </>
      ) : null}
    </section>
  )
}

function IconsScreen({ spaceId, branchId }: { spaceId: string; branchId: string }) {
  const { t } = useTranslation()
  const space = useSpaceCapabilities(spaceId)
  const canWrite = space.can('cartographie:write')
  const answer = useSequenceIcons(spaceId, branchId)
  const [search, setSearch] = useState('')
  const [editing, setEditing] = useState<Editing | null>(null)
  const [removing, setRemoving] = useState<SequenceIcon | null>(null)
  const needle = asciiLower(search.trim())
  const icons = (answer.data?.icons ?? []).filter((icon) => !needle || asciiLower(icon.name).includes(needle))
  return (
    <main>
      <div className="breadcrumb">
        {t('cartoTitle')} › <Link to={SEQUENCES_TAB_PATH}>{t('cartoTabSequences')}</Link> › {t('sequenceIconsTitle')}
      </div>
      <div className="page-head">
        <div>
          <h1 className="page-title">{t('sequenceIconsTitle')}</h1>
          <p className="page-sub">{t('sequenceIconsSubtitle')}</p>
        </div>
        <div className="page-actions">
          <Link to={SEQUENCES_TAB_PATH} className="btn">
            {t('sequenceIconsBack')}
          </Link>
          {canWrite ? (
            <button type="button" className="btn btn-primary" onClick={() => setEditing({ mode: 'add' })}>
              {t('sequenceIconsNew')}
            </button>
          ) : null}
        </div>
      </div>
      <ErrorList messages={answer.error ? errorMessages(t, answer.error) : []} />
      {answer.isLoading ? <p className="muted">{t('loading')}</p> : null}
      <SpaceGap spaceId={spaceId} branchId={branchId} canWrite={canWrite} />
      {answer.data && answer.data.problems.length > 0 ? <IconProblems problems={answer.data.problems} /> : null}
      {answer.data ? (
        <section className="panel carto-section stack" aria-label={t('sequenceIconsCatalog')}>
          <h2 className="carto-detail-title">{t('sequenceIconsCatalog')}</h2>
          <div className="carto-filter-row">
            <input
              type="search"
              className="input carto-object-search"
              aria-label={t('sequenceIconsSearch')}
              placeholder={t('sequenceIconsSearch')}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          {icons.length === 0 ? (
            <p className="empty-note">{t('sequenceIconsNone')}</p>
          ) : (
            <table className="table">
              <thead>
                <tr>
                  <th>{t('sequenceIconsPreview')}</th>
                  <th>{t('sequenceIconsName')}</th>
                  <th>{t('sequenceIconsOrigin')}</th>
                  <th>{t('sequenceIconsTypes')}</th>
                  {canWrite ? <th aria-label={t('sequenceIconsActions')} /> : null}
                </tr>
              </thead>
              <tbody>
                {icons.map((icon) => (
                  <tr key={icon.name}>
                    <td>
                      <SequenceIconPreview svg={icon.svg} large />
                    </td>
                    <td className="mono">{icon.name}</td>
                    <td>{originLabel(t, icon)}</td>
                    <td className="muted small">{icon.types.join(', ')}</td>
                    {canWrite ? (
                      <td>
                        {/* Une icône d'Ossie ne se remplace ni ne se retire : on l'écrase en
                            ajoutant une icône de l'espace du même nom. */}
                        {icon.origin === 'espace' ? (
                          <div className="row">
                            <button type="button" className="btn btn-sm" onClick={() => setEditing({ mode: 'replace', icon })}>
                              {t('sequenceIconsReplace')}
                            </button>
                            <button type="button" className="btn btn-sm btn-danger" onClick={() => setRemoving(icon)}>
                              {t('sequenceIconsRemove')}
                            </button>
                          </div>
                        ) : null}
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      ) : null}
      {editing && answer.data ? (
        <IconDialog spaceId={spaceId} branchId={branchId} editing={editing} maxBytes={answer.data.max_bytes} onClose={() => setEditing(null)} />
      ) : null}
      {removing ? <RemoveDialog spaceId={spaceId} branchId={branchId} icon={removing} onClose={() => setRemoving(null)} /> : null}
    </main>
  )
}

function originLabel(t: (key: string) => string, icon: SequenceIcon): string {
  if (icon.origin === 'ossie') return t('sequenceIconsOriginOssie')
  return icon.overrides ? t('sequenceIconsOriginOverrides') : t('sequenceIconsOriginSpace')
}

/** Les fichiers du dossier que rien ne reconnaît : signalés, jamais supprimés (enabler). */
function IconProblems({ problems }: { problems: CartoProblem[] }) {
  const { t } = useTranslation()
  return (
    <section className="panel carto-section" aria-label={t('sequenceIconsProblems')}>
      <h2 className="carto-detail-title">{t('sequenceIconsProblems')}</h2>
      <p className="muted small">{t('sequenceIconsProblemsHint')}</p>
      <ul className="carto-problems">
        {problems.map((p) => (
          <li key={`${p.path}:${p.code}`}>
            <span className="mono">{p.path}</span> —{' '}
            {p.code === 'sequence_icon_file_unknown'
              ? t('sequenceIconsUnknownFile')
              : t(`errors.carto_${p.code}`, { detail: p.detail, name: p.detail, defaultValue: p.code })}
          </li>
        ))}
      </ul>
    </section>
  )
}

function useApplyIcons(spaceId: string, branchId: string) {
  const queryClient = useQueryClient()
  return async (saved: SequenceIconsAnswer) => {
    queryClient.setQueryData(sequenceIconsKey(spaceId, branchId), saved)
    // Le fichier part au brouillon : la liste des changements et la publication le montrent ;
    // les vignettes et les séquences ouvertes ensuite dessinent le nouveau catalogue.
    await Promise.all(SEQUENCE_DRAWING_INVALIDATED.map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
  }
}

/** Ajouter (nom proposé depuis le fichier, modifiable) ou remplacer (même nom) une icône de
 * l'espace : on dépose un fichier `.svg` ou on colle le texte. Un refus du serveur s'affiche
 * dans la fenêtre, et rien n'est écrit. */
function IconDialog({
  spaceId,
  branchId,
  editing,
  maxBytes,
  onClose,
}: {
  spaceId: string
  branchId: string
  editing: Editing
  maxBytes: number
  onClose: () => void
}) {
  const { t } = useTranslation()
  const apply = useApplyIcons(spaceId, branchId)
  const replacing = editing.mode === 'replace' ? editing.icon : null
  const [name, setName] = useState(replacing?.name ?? '')
  const [svg, setSvg] = useState('')
  const [readError, setReadError] = useState('')
  const save = useMutation({
    mutationFn: () =>
      replacing ? api.replaceSequenceIcon(spaceId, branchId, replacing.name, svg) : api.addSequenceIcon(spaceId, branchId, name.trim(), svg),
    onSuccess: async (saved) => {
      await apply(saved)
      onClose()
    },
  })
  const pick = (file: File | undefined) => {
    setReadError('')
    if (!file) return
    // Trop gros : refusé avant l'envoi, avec le même seuil que le serveur.
    if (file.size > maxBytes) {
      setReadError(t('errors.carto_sequence_icon_too_large'))
      return
    }
    if (!replacing && !name.trim()) setName(iconNameFromFile(file.name))
    void file.text().then(setSvg)
  }
  return (
    <Dialog
      title={replacing ? t('sequenceIconsReplaceTitle', { name: replacing.name }) : t('sequenceIconsAddTitle')}
      busy={save.isPending}
      canSave={svg.trim() !== '' && (replacing !== null || name.trim() !== '')}
      error={save.error}
      onSave={() => save.mutate()}
      onClose={onClose}
      saveLabel={replacing ? t('sequenceIconsReplace') : t('sequenceIconsAdd')}
    >
      <label className="stack">
        {t('sequenceIconsFile')}
        <input type="file" accept=".svg,image/svg+xml" onChange={(e) => pick(e.target.files?.[0])} />
      </label>
      <ErrorList messages={readError ? [readError] : []} />
      <label className="stack">
        {t('sequenceIconsPaste')}
        <textarea className="input mono" rows={6} value={svg} onChange={(e) => setSvg(e.target.value)} spellCheck={false} />
      </label>
      {replacing ? null : (
        <div className="stack">
          <label className="stack">
            {t('sequenceIconsName')}
            <input className="input mono" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <span className="muted small">{t('sequenceIconsNameHint')}</span>
        </div>
      )}
    </Dialog>
  )
}

/** Confirmation du retrait (critère 4 du ticket) : ce que deviennent les séquences qui la
 * citent. Leur nombre n'est pas compté : l'index des documents ne le donne pas sans relire
 * chaque annexe, d'où un avertissement générique ; les types qui la proposent, eux, sont
 * connus et nommés. */
function RemoveDialog({ spaceId, branchId, icon, onClose }: { spaceId: string; branchId: string; icon: SequenceIcon; onClose: () => void }) {
  const { t } = useTranslation()
  const apply = useApplyIcons(spaceId, branchId)
  const remove = useMutation({
    mutationFn: () => api.removeSequenceIcon(spaceId, branchId, icon.name),
    onSuccess: async (saved) => {
      await apply(saved)
      onClose()
    },
  })
  return (
    <div className="modal-backdrop">
      <div role="alertdialog" aria-modal="true" aria-label={t('sequenceIconsRemoveTitle', { name: icon.name })} className="panel modal-panel stack">
        <h2>{t('sequenceIconsRemoveTitle', { name: icon.name })}</h2>
        <p>{icon.overrides ? t('sequenceIconsRemoveRestores') : t('sequenceIconsRemoveBlank')}</p>
        {icon.types.length > 0 ? <p className="muted">{t('sequenceIconsRemoveTypes', { types: icon.types.join(', ') })}</p> : null}
        <ErrorList messages={remove.error ? errorMessages(t, remove.error) : []} />
        <div className="row modal-foot">
          <button type="button" className="btn" onClick={onClose}>
            {t('cancelEdit')}
          </button>
          <BusyButton type="button" className="btn btn-danger" busy={remove.isPending} busyText={t('cartoDeleteBusy')} onClick={() => remove.mutate()}>
            {t('sequenceIconsRemoveYes')}
          </BusyButton>
        </div>
      </div>
    </div>
  )
}
