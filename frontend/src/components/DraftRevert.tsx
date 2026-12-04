import { type ReactNode, createContext, useContext, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from './BusyButton'
import { ErrorList } from './ErrorList'
import type { DraftFile } from './DraftTree'

// Annuler des modifications du brouillon (ticket 0016cb80) : un objet, un dossier (toute
// une source `sources/<slug>/`, pour défaire sa suppression d'un coup), un bloc, ou tout
// le brouillon. L'objet annulé redevient la version publiée actuelle ; un objet créé dans
// le brouillon est perdu définitivement — la confirmation liste ce qui sera perdu et le
// dit. Le geste est porté par un contexte pour que l'arbre, les blocs et la vue par source
// le proposent sans recevoir chacun l'appel et la fenêtre.
//
// Défaire la suppression d'une source rend son manifeste et ses assets, pas ses objets
// raw : ils ont quitté la base à la suppression (ticket 1e5b3664, décision de Gael). Le
// bouton d'une source supprimée et la fenêtre de confirmation disent qu'il faudra la
// recollecter.

export interface RevertSelection {
  paths?: string[]
  /** Dossiers, terminés par « / ». */
  prefixes?: string[]
  all?: boolean
}

export function selected(files: readonly DraftFile[], s: RevertSelection): DraftFile[] {
  return files.filter(
    (f) => s.all || (s.paths ?? []).includes(f.path) || (s.prefixes ?? []).some((p) => f.path.startsWith(p)),
  )
}

const SOURCE_MANIFEST = /^sources\/([^/]+)\/manifest\.yaml$/

/** Les sources dont ces fichiers défont la suppression : leur manifeste est supprimé dans
 *  le brouillon. */
export function deletedSources(files: readonly DraftFile[]): string[] {
  return files.flatMap((f) => {
    const found = f.state === 'deleted' ? SOURCE_MANIFEST.exec(f.path) : null
    return found ? [found[1]] : []
  })
}

/** La sélection vise une seule source (son dossier ou son manifeste), supprimée dans le
 *  brouillon ? Les blocs et « Tout annuler » gardent leur libellé : la fenêtre le dit. */
function restoresOneSource(files: readonly DraftFile[], s: RevertSelection): boolean {
  const prefixes = s.prefixes ?? []
  const paths = s.paths ?? []
  const target =
    prefixes.length === 1 && paths.length === 0
      ? /^sources\/([^/]+)\/$/.exec(prefixes[0])
      : paths.length === 1 && prefixes.length === 0
        ? SOURCE_MANIFEST.exec(paths[0])
        : null
  return target !== null && deletedSources(files).includes(target[1])
}

interface RevertContext {
  ask: (s: RevertSelection) => void
  files: readonly DraftFile[]
}

const Ctx = createContext<RevertContext | null>(null)

/** Le geste « Annuler » sur un objet, un dossier ou un bloc ; absent hors du fournisseur
 *  (lecture seule, écrans qui n'écrivent pas le brouillon). */
export function RevertButton({
  selection,
  name,
  text,
}: {
  selection: RevertSelection
  name: string
  /** Libellé visible (« Tout annuler ») au lieu de l'icône seule. */
  text?: string
}) {
  const { t } = useTranslation()
  const ctx = useContext(Ctx)
  if (!ctx) return null
  const label = text ?? t(restoresOneSource(ctx.files, selection) ? 'draftRevertSource' : 'draftRevertOne', { name })
  return (
    <button type="button" className="btn btn-sm draft-revert" aria-label={label} title={label} onClick={() => ctx.ask(selection)}>
      {text ?? '↶'}
    </button>
  )
}

/** Fichiers listés dans la confirmation ; au-delà, un nombre. */
const LISTED = 30

export function DraftRevertProvider({
  spaceId,
  branchId,
  files,
  frozen,
  onDone,
  children,
}: {
  spaceId: string
  branchId: string
  files: readonly DraftFile[]
  /** Publication en attente : le brouillon est figé, aucun geste n'est proposé. */
  frozen: boolean
  onDone: (lines: string[]) => void
  children: ReactNode
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [asked, setAsked] = useState<RevertSelection | null>(null)
  const revert = useMutation({
    mutationFn: (s: RevertSelection) => api.revertDraft(spaceId, branchId, s),
    onSuccess: async (res) => {
      setAsked(null)
      onDone([t('draftRevertDone', { count: res.reverted.length })])
      await queryClient.invalidateQueries()
    },
  })
  const taken = asked ? selected(files, asked) : []
  const lost = taken.filter((f) => f.state === 'created')
  const recollect = deletedSources(taken)
  return (
    <Ctx.Provider value={frozen ? null : { ask: (s) => { revert.reset(); setAsked(s) }, files }}>
      {children}
      {asked ? (
        <div className="modal-backdrop">
          <div className="panel modal-panel stack" role="dialog" aria-modal="true" aria-label={t('draftRevertTitle')}>
            <h2 className="section-title">{t('draftRevertTitle')}</h2>
            <p>{t('draftRevertSummary', { count: taken.length })}</p>
            <ul className="list-plain stack stack-tight small" aria-label={t('draftRevertList')}>
              {taken.slice(0, LISTED).map((f) => (
                <li key={f.path}>
                  <code>{f.path}</code> <span className="pill">{t(`draftState_${f.state}`)}</span>
                </li>
              ))}
              {taken.length > LISTED ? (
                <li className="muted">{t('draftRevertMore', { count: taken.length - LISTED })}</li>
              ) : null}
            </ul>
            {lost.length > 0 ? (
              <p className="text-warn" role="alert">
                {t('draftRevertLost', { count: lost.length })}
              </p>
            ) : null}
            {recollect.length > 0 ? (
              <p className="text-warn">
                {t('draftRevertRecollect', { count: recollect.length, sources: recollect.join(', ') })}
              </p>
            ) : null}
            <ErrorList messages={revert.error ? errorMessages(t, revert.error) : []} />
            <div className="row">
              <BusyButton
                type="button"
                className="btn btn-danger"
                busy={revert.isPending}
                busyText={t('draftRevertBusy')}
                disabled={taken.length === 0}
                onClick={() => revert.mutate(asked)}
              >
                {t('draftRevertConfirm', { count: taken.length })}
              </BusyButton>
              <button type="button" className="btn" onClick={() => setAsked(null)}>
                {t('cancel')}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </Ctx.Provider>
  )
}
