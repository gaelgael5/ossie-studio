import { type ReactNode, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isApiImportFormat } from '../apiClient'
import type { ImportReview, ImportShown, ImportsApi, ImportRunResult, ImportTrial, ReferentielImportDetail } from '../apiClient'
import { ApiRequestError, errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { IconButton } from '../components/IconButton'
import { ErrorList } from '../components/ErrorList'
import { ImportReport, TaggedLines } from './ImportReport'
import { keyOf, refusalOf, replayTrial, useAddToReferentiel, useTagReferentiels } from './AddToReferentiel'
import { useSpaceCapabilities } from '../spaceCapabilities'

// « Importer » (ticket a909dc66), dans le sous-onglet Template JSLT : écrire les
// valeurs du fichier (l'exemple ou un autre) dans les modifications de la personne.
// Depuis le ticket 91ce0a65 (Gael : « je voudrais qu'ils tiennent sur une ligne ;
// remplace par des icônes »), deux icônes sur la ligne des actions du template,
// après « Tester » et « Résoudre » (`leading`) : « Importer le fichier d'exemple »
// et « Importer un fichier… », qui part dès le fichier choisi. Plus de choix par
// boutons radio. Tout ou rien. Fusion seulement : les absents suivent la stratégie
// de suppression de l'import (ticket 6d36073b, réglée dans « Fichier d'exemple ») ;
// les éléments gardés car encore utilisés ont leur page.
// À l'écran seulement : les API des référentiels sont en lecture seule (Gael).
// L'import applique le template **enregistré** : tant que celui affiché ne l'est pas,
// le bouton attend.
// Lignes taguées (ticket 43478978, Gael : « taguer la ligne et laisser l'utilisateur
// la refuser ») : si le fichier en a, le serveur s'arrête avant d'écrire et les rend ;
// on coche « Refuser » sur celles qu'on ne veut pas, puis on confirme l'import du
// même fichier.
// Formats d'API (« API REST », ticket cca4fc61 ; « GraphQL », ticket 28032759) :
// « Importer depuis l'API » ; le serveur refait l'appel (la requête et le secret
// affichés, `shown.rest`), aucun fichier ne part du navigateur.

// Ce qu'un import abouti rend périmé : ses propres écrans, le brouillon, et ce que
// la cible déclare (valeurs d'un référentiel, objets de la cartographie).
const QUERIES = ['referentielImport', 'referentielImports', 'draft', 'draftChanges']

const ACTIONS = ['create', 'update', 'delete'] as const

/** Les actions que l'essai annonce refusées, dans l'ordre de l'écran ; une valeur inconnue
 * d'un serveur plus récent est ignorée plutôt que montrée en code. */
function forbiddenOf(trial: ImportTrial | null): string[] {
  const listed = trial?.forbidden_actions
  return Array.isArray(listed) ? ACTIONS.filter((action) => listed.includes(action)) : []
}

/** Les nombres du compte rendu d'essai : `new`, `modified` + `replaced` (même clé, l'objet
 * existant change), `deleted` ; la phrase sans nombre quand le compte rendu n'en porte pas. */
function forbiddenText(t: TFunction, action: string, trial: ImportTrial | null): string {
  const count =
    action === 'create' ? trial?.new : action === 'update' ? (trial?.modified ?? 0) + (trial?.replaced ?? 0) : trial?.deleted
  return count ? t(`refImportForbidden_${action}`, { count }) : t(`refImportForbidden_${action}_nocount`)
}

/** Le refus 403 `kind_forbidden` de l'import réel (course : le droit a changé depuis l'essai)
 * se dit avec l'action et le titre du type ; les autres erreurs gardent leur message. */
function runMessages(t: TFunction, error: unknown, typeTitle?: string): string[] {
  if (error instanceof ApiRequestError && error.body.error === 'kind_forbidden' && typeTitle) {
    const action = error.body.error_args?.action
    return [
      t('refImportKindForbidden', {
        action: t(`kindAction.${String(action)}`, { defaultValue: String(action) }).toLocaleLowerCase(),
        type: typeTitle,
      }),
    ]
  }
  return errorMessages(t, error)
}

export function ImportRunPanel({
  imports,
  detail,
  shown,
  leading,
  readOnly = false,
  toolbarHost = null,
  disabled = false,
  onDeleteObject,
  trial = null,
  typeTitle,
}: {
  imports: ImportsApi
  detail: ReferentielImportDetail
  /** Le contenu affiché non enregistré (ticket c8cdafe4) : l'import l'applique, sans
   * rien enregistrer. Remplace l'ancien blocage « enregistrez d'abord » (c7610715). */
  shown?: ImportShown
  /** Les icônes qui précèdent celles de l'import sur la même ligne. */
  leading?: ReactNode
  /** Sans le droit de modifier : pas d'import, seules les icônes de `leading`. */
  readOnly?: boolean
  /** Ticket 21e44635 : la ligne d'icônes se pose là (ligne des sous-onglets). */
  toolbarHost?: HTMLElement | null
  /** Rien ne peut partir en l'état (formats d'API : requête mal formée ou, GraphQL,
   * invalide par rapport au contrat). */
  disabled?: boolean
  /** « Supprimer » un objet cité par une erreur de dédoublonnage (ticket 468a71e0), dans
   * le compte rendu de l'import comme dans celui de l'essai. */
  onDeleteObject?: (ref: string) => Promise<void>
  /** Le dernier essai : ses `forbidden_actions` disent ce que les droits par type refuseraient
   * à l'import réel (ticket 3 bis de l'epic 55308e93). */
  trial?: ImportTrial | null
  /** Le titre du type importé, pour le refus du serveur ; la clé du refus en l'absence. */
  typeTitle?: string
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  // Le fichier du dernier import lancé (undefined : l'exemple), repris pour
  // confirmer l'import après la revue des lignes taguées.
  const [file, setFile] = useState<File | undefined>(undefined)
  // Ce que le dernier import lancé a utilisé (ticket E7) : le fichier envoyé (celui
  // choisi, ou l'exemple en attente) et le contenu affiché d'alors. Le CSV des erreurs
  // se calcule avec, pour lister les erreurs de cet import-là, même si la page a changé.
  const [ran, setRan] = useState<{ file?: File; shown?: ImportShown } | null>(null)
  const picker = useRef<HTMLInputElement>(null)
  const [done, setDone] = useState<ImportRunResult | null>(null)
  const [refused, setRefused] = useState<ImportTrial | null>(null)
  // Les lignes taguées à revoir, et celles que la personne refuse.
  const [review, setReview] = useState<ImportTrial | null>(null)
  const [refuse, setRefuse] = useState<Set<string>>(new Set())
  // « Ajouter au référentiel » (ticket dbec182b) : après l'ajout, les lignes taguées sont
  // revérifiées ; celles qui ne sont plus en erreur disparaissent (et leur case « Refuser »
  // avec elles). Plus aucune : la revue se ferme, l'import se relance sans avertissement.
  // L'espace et la branche de la cible, lus dans l'adresse de ses imports (le panneau sert
  // aux référentiels comme à la cartographie, hors du fournisseur d'espace dans les tests).
  const [, spaceId, branchId] = /^\/api\/spaces\/([^/]+)\/branches\/([^/]+)\//.exec(imports.base) ?? []
  const canAdd = useSpaceCapabilities(spaceId ?? null).can('referentiels:write') && !readOnly
  const [cleared, setCleared] = useState(false)
  const referentiels = useTagReferentiels(spaceId ?? '', branchId ?? '', review?.tagged_lines ?? [], canAdd && !!spaceId && !!branchId)
  const addValue = useAddToReferentiel(spaceId ?? '', branchId ?? '', (referentiel, value) => {
    if (!review) return
    const next = replayTrial(review, new Map([[referentiel, new Set([value])]]))
    const kept = new Set((next.tagged_lines ?? []).map((l) => l.where))
    setRefuse((prev) => new Set([...prev].filter((where) => kept.has(where))))
    if (kept.size === 0) {
      setReview(null)
      setCleared(true)
      run.reset()
    } else setReview(next)
  })
  const run = useMutation({
    // Le fichier d'exemple en attente part comme fichier importé : le serveur n'a
    // que l'exemple enregistré.
    mutationFn: ({ source, decision }: { source?: File; decision?: ImportReview }) => {
      setRan({ file: source ?? shown?.example, shown })
      return imports.run(detail.slug, source ?? shown?.example, decision, shown)
    },
    onMutate: () => {
      setDone(null)
      setRefused(null)
      setCleared(false)
    },
    onSuccess: async (result) => {
      setDone(result)
      setReview(null)
      setRefuse(new Set())
      await Promise.all([...QUERIES, ...imports.invalidates].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
    },
    onError: (error) => {
      if (error instanceof ApiRequestError && error.body.error === 'import_refused') {
        setRefused((error.body.error_args?.report as ImportTrial | undefined) ?? null)
        setReview(null)
      }
      if (error instanceof ApiRequestError && error.body.error === 'import_review_required') {
        setReview((error.body.error_args?.report as ImportTrial | undefined) ?? null)
        setRefuse(new Set())
      }
    },
  })
  // « Supprimer les éléments créés par cet import » (ticket e962319e) : confirmée sur
  // place ; son compte rendu prend la place de celui d'un import.
  const [purging, setPurging] = useState(false)
  const [purged, setPurged] = useState(false)
  const purge = useMutation({
    mutationFn: () => imports.deleteCreated(detail.slug),
    onMutate: () => {
      setDone(null)
      setRefused(null)
    },
    onSuccess: async (result) => {
      setDone(result)
      setPurged(true)
      setPurging(false)
      await Promise.all([...QUERIES, ...imports.invalidates].map((k) => queryClient.invalidateQueries({ queryKey: [k] })))
    },
  })
  const reviewing = run.error instanceof ApiRequestError && run.error.body.error === 'import_review_required'
  const reset = () => {
    setReview(null)
    setRefuse(new Set())
    run.reset()
  }
  const start = (source?: File) => {
    reset()
    setPurged(false)
    setPurging(false)
    setFile(source)
    run.mutate({ source })
  }
  const blocked = review !== null || run.isPending
  // Le CSV des erreurs de l'import affiché : son template et son fichier (ticket E7) ;
  // sans template ni fichier, le serveur prend l'enregistré. Les réglages de lecture non
  // enregistrés ne partent pas : la route n'en reçoit pas.
  const ranCsv = () => ({
    template: ran?.shown?.template,
    file: ran?.file,
    rest: ran?.shown?.rest,
    dedup: ran?.shown?.dedup,
    force: ran?.shown?.force,
  })
  // Les relations forcées (ticket 976a3dc3) sont un choix de l'essai, pas un contenu non enregistré.
  const unsaved = shown !== undefined && Object.entries(shown).some(([name, v]) => name !== 'force' && v !== undefined)
  // Absent (ancien serveur, référentiel) ou vide : rien ne s'affiche ni ne se bloque. Un
  // essai refait remplace le précédent : la liste vide d'un essai plus récent débloque.
  const forbidden = forbiddenOf(trial)
  const noRight = !readOnly && forbidden.length > 0
  const exampleName = shown?.example?.name ?? detail.example_name
  const rest = isApiImportFormat(detail.format)
  const toolbar = (
    <div className="row ref-template-toolbar" role="toolbar" aria-label={t('refImportActions')}>
      {leading}
      {!readOnly ? (
        <>
          <IconButton
            icon="import"
            label={rest ? t('refImportDoRest') : t('refImportDoExample', { name: exampleName })}
            disabled={noRight || blocked || disabled || (!rest && detail.example_size === 0 && !shown?.example)}
            tooltip={noRight ? t('refImportForbiddenTooltip') : undefined}
            aria-busy={run.isPending && file === undefined}
            onClick={() => start(undefined)}
          />
          {rest ? null : (
            <IconButton
              icon="upload"
              label={t('refImportDoFile')}
              disabled={noRight || blocked || disabled}
              tooltip={noRight ? t('refImportForbiddenTooltip') : undefined}
              onClick={() => picker.current?.click()}
            />
          )}
          <IconButton
            icon="delete"
            label={t('refImportDeleteCreated')}
            disabled={blocked || purge.isPending}
            aria-busy={purge.isPending}
            onClick={() => {
              purge.reset()
              setPurging(true)
            }}
          />
          <input
            ref={picker}
            type="file"
            hidden
            aria-label={t('refImportFile')}
            accept={detail.format === 'csv' ? '.csv,text/csv' : detail.format === 'xlsx' ? '.xlsx' : '.json,application/json'}
            onChange={(e) => {
              const chosen = e.target.files?.[0]
              e.target.value = ''
              if (chosen) start(chosen)
            }}
          />
        </>
      ) : null}
      {run.isPending ? <span className="muted small">{t('refImportDoBusy')}</span> : null}
    </div>
  )
  return (
    <section className="stack ref-import-run" aria-label={t('refImportRunTitle')}>
      {toolbarHost ? createPortal(toolbar, toolbarHost) : toolbar}
      {readOnly ? null : <p className="muted small">{t(`refImportDeletionHelp_${detail.deletion}`)}</p>}
      {!readOnly && unsaved ? <p className="muted small">{t('refImportUsesShown')}</p> : null}
      {noRight ? (
        <div className="notice text-warn stack stack-tight" role="status" aria-label={t('refImportForbiddenTitle')}>
          <strong>{t('refImportForbiddenTitle')}</strong>
          {forbidden.map((action) => (
            <span key={action}>{forbiddenText(t, action, trial)}</span>
          ))}
        </div>
      ) : null}
      <ErrorList messages={run.error && !reviewing ? runMessages(t, run.error, typeTitle) : []} />
      <ErrorList messages={purge.error ? errorMessages(t, purge.error) : []} />
      {purging ? (
        <div className="row notice" role="group" aria-label={t('refImportDeleteCreated')}>
          <span>{t('refImportDeleteCreatedConfirm')}</span>
          <BusyButton
            type="button"
            className="btn btn-danger btn-sm"
            busy={purge.isPending}
            busyText={t('cartoDeleteBusy')}
            onClick={() => purge.mutate()}
          >
            {t('refImportDeleteCreatedYes')}
          </BusyButton>
          <button type="button" className="btn btn-sm" disabled={purge.isPending} onClick={() => setPurging(false)}>
            {t('cancelEdit')}
          </button>
        </div>
      ) : null}
      {review ? (
        <section className="panel stack ref-import-review" aria-label={t('refImportReviewTitle')}>
          <h5>{t('refImportReviewTitle')}</h5>
          <p className="small">{t('refImportReviewHelp', { count: review.tagged ?? 0 })}</p>
          <ErrorList messages={addValue.error ? errorMessages(t, addValue.error) : []} />
          <TaggedLines
            lines={review.tagged_lines ?? []}
            add={
              canAdd
                ? {
                    refusal: (tag) => refusalOf(referentiels.get(tag.referentiel)),
                    busy: (tag) =>
                      addValue.isPending && addValue.variables?.tag.referentiel === tag.referentiel && addValue.variables.tag.value === tag.value,
                    onAdd: (tag) => addValue.mutate({ tag, key: keyOf(referentiels.get(tag.referentiel)) }),
                  }
                : undefined
            }
            refuse={{
              refused: refuse,
              onToggle: (where) =>
                setRefuse((prev) => {
                  const next = new Set(prev)
                  if (next.has(where)) next.delete(where)
                  else next.add(where)
                  return next
                }),
            }}
          />
          <div className="row">
            <button type="button" className="btn" onClick={reset}>
              {t('cancelEdit')}
            </button>
            <BusyButton
              type="button"
              className="btn btn-primary"
              busy={run.isPending}
              busyText={t('refImportDoBusy')}
              onClick={() => run.mutate({ source: file, decision: { refuse: [...refuse] } })}
            >
              {refuse.size === 0 ? t('refImportReviewDoAll') : t('refImportReviewDo', { count: refuse.size })}
            </BusyButton>
          </div>
        </section>
      ) : null}
      {cleared ? (
        <p className="text-ok" role="status">
          {t('refImportAddCleared')}
        </p>
      ) : null}
      {done ? (
        <div className="stack">
          <p className={done.revision ? 'text-ok' : 'muted'}>
            {purged
              ? done.deleted
                ? t('refImportDeletedCreated', { count: done.deleted })
                : t('refImportDeletedNothing')
              : done.revision
                ? t('refImportDone', { file: done.file })
                : t('refImportNoChange', { file: done.file })}
          </p>
          {done.kept_in_use ? (
            <p className="text-warn">
              {t('refImportKeptInUse', { count: done.kept_in_use })}{' '}
              <Link to={imports.runPath(detail.slug, done.run_id)}>{t('refImportKeptInUseSee')}</Link>
            </p>
          ) : null}
          {done.errors ? (
            // Import partiel (ticket e55c6b19) : les lignes en erreur n'ont pas été écrites.
            <p className="text-warn" role="status">
              {t('refImportPartial', { count: done.errors })}
            </p>
          ) : null}
          <ImportReport
            report={done}
            after
            itemPath={imports.itemPath}
            onDeleteObject={onDeleteObject}
            download={
              done.errors
                ? { fetch: () => imports.errorsCsv(detail.slug, ranCsv()), name: `erreurs-${detail.slug}.csv` }
                : undefined
            }
          />
        </div>
      ) : null}
      {refused ? (
        <ImportReport
          report={refused}
          source={ran?.shown?.template ?? detail.template}
          itemPath={imports.itemPath}
          onDeleteObject={onDeleteObject}
          // Le fichier et le template de l'import refusé (tickets 941de5c4, E7).
          download={{ fetch: () => imports.errorsCsv(detail.slug, ranCsv()), name: `erreurs-${detail.slug}.csv` }}
        />
      ) : null}
    </section>
  )
}
