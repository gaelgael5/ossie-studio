import { Suspense, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { ContratDetail, ContratVersionItem } from '../apiClient'
import { errorMessages } from '../errors'
import { BusyButton } from '../components/BusyButton'
import { ErrorList } from '../components/ErrorList'
import { MarkdownView } from '../components/MarkdownView'
import { lazyChunk } from '../lazyChunk'
import { useCompanion } from '../companion/CompanionProvider'
import { useUnsaved } from '../referentiels/unsaved'

// Description d'un contrat (Gael, 07/12/2026 : « sur les contrats il manque un champ pour la
// description »). Du Markdown, comme la documentation d'un objet de la cartographie : même
// éditeur, ouvert sur place, enregistré par « Enregistrer » (une écriture dans le brouillon,
// pas une à chaque frappe). Rangée dans le manifeste (`description`), vide : aucune.
const MarkdownEditor = lazyChunk(() => import('../components/MarkdownEditor'))

/** La version reconstruite depuis le code la plus récente (ticket 17e78b64, décision de
 *  Gael) : les versions sont rangées de la plus ancienne à la plus récente. */
export function latestCodeVersion(contract: ContratDetail): ContratVersionItem | null {
  return [...contract.versions].reverse().find((v) => v.from_code) ?? null
}

/** Pourquoi « Générer » ne peut pas servir (clé de traduction), ou null. */
function generateBlocked(companion: ReturnType<typeof useCompanion>): string | null {
  if (!companion?.companion) return 'contratDescriptionGenerateNoCompanion'
  if (!companion.companion.linked) return 'contratDescriptionGenerateNotLinked'
  if (companion.needsChoice) return 'contratDescriptionGenerateNeedsChoice'
  return null
}

export function ContractDescriptionSection({
  spaceId,
  branchId,
  contract,
  editable,
}: {
  spaceId: string
  branchId: string
  contract: ContratDetail
  editable: boolean
}) {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const companion = useCompanion()
  const description = contract.description ?? ''
  // Le texte en cours d'écriture ; null : lecture.
  const [draft, setDraft] = useState<string | null>(null)
  // « Générer » demandé pendant une écriture non enregistrée : la question est posée.
  const [asking, setAsking] = useState(false)
  const codeVersion = latestCodeVersion(contract)
  const blocked = generateBlocked(companion)
  const dirty = draft !== null && draft.trim() !== description.trim()

  // Câblage seulement (Gael, 18/12/2026 : « pour le moment on s'occupe des câblages ») :
  // la demande désigne le contrat et sa version, sans rien fixer du contenu ni de la forme
  // de la description — ce sera une skill du compagnon. Le compagnon lit par les primitives
  // MCP et écrit `$.description` ; chaque écriture passe par la confirmation du volet, et
  // l'écran se relit après une écriture acceptée (`refreshScreen` du volet).
  const generate = () => {
    if (!companion || !codeVersion) return
    setAsking(false)
    setDraft(null)
    companion.setOpen(true)
    void companion.send(
      t('contratDescriptionGeneratePrompt', {
        key: contract.key,
        name: contract.name,
        version: codeVersion.name,
        space: spaceId,
      }),
    )
  }
  const onGenerate = () => (dirty ? setAsking(true) : generate())

  const save = useMutation({
    mutationFn: (text: string) => api.saveContratDescription(spaceId, branchId, contract.key, text),
    onSuccess: async (saved) => {
      setDraft(null)
      queryClient.setQueryData(['contrat', spaceId, branchId, contract.key], saved)
      await Promise.all(['contrats', 'draft', 'draftChanges'].map((key) => queryClient.invalidateQueries({ queryKey: [key] })))
      if (asking) generate()
    },
  })
  // Garde de sortie (ticket 2 de l'epic « Ne jamais perdre une saisie ») : quitter la fiche
  // avec une description en cours d'écriture le demande.
  useUnsaved(
    'contrat-description',
    { label: t('contratDescription'), dirty: editable && dirty, saveable: true },
    () => save.mutateAsync((draft ?? description).trim()),
    () => setDraft(null),
  )
  const generateButton =
    editable && codeVersion ? (
      <button
        type="button"
        className="btn btn-sm"
        disabled={blocked !== null || save.isPending}
        title={blocked ? t(blocked) : t('contratDescriptionGenerateHint', { version: codeVersion.name })}
        onClick={onGenerate}
      >
        {t('contratDescriptionGenerate')}
      </button>
    ) : null
  return (
    <section className="panel stack stack-tight" aria-label={t('contratDescription')}>
      <h2 className="panel-label">{t('contratDescription')}</h2>
      <ErrorList messages={save.error ? errorMessages(t, save.error) : []} />
      {draft === null ? (
        <>
          {description ? (
            <MarkdownView markdown={description} label={t('contratDescription')} />
          ) : (
            <p className="muted">{t('contratDescriptionNone')}</p>
          )}
          {editable ? (
            <div className="row">
              <button type="button" className="btn btn-sm" onClick={() => setDraft(description)}>
                {description ? t('contratDescriptionEdit') : t('contratDescriptionAdd')}
              </button>
              {generateButton}
            </div>
          ) : null}
        </>
      ) : (
        <>
          <div className="carto-doc carto-doc-editor">
            <Suspense fallback={<p className="muted">{t('loading')}</p>}>
              <MarkdownEditor
                initial={description}
                label={t('contratDescription')}
                fill
                onReady={() => undefined}
                onChange={setDraft}
              />
            </Suspense>
          </div>
          <div className="row">
            <BusyButton
              type="button"
              className="btn btn-primary btn-sm"
              busy={save.isPending}
              busyText={t('contratSaving')}
              onClick={() => save.mutate(draft.trim())}
            >
              {t('contratDescriptionSave')}
            </BusyButton>
            <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => setDraft(null)}>
              {t('cancelEdit')}
            </button>
            {generateButton}
          </div>
          {asking ? (
            // Rien ne se perd sans confirmation : la génération remplacerait ce qui est en
            // cours d'écriture.
            <div className="banner banner-warn stack stack-tight" role="alertdialog" aria-label={t('contratDescriptionGenerateUnsaved')}>
              <p>{t('contratDescriptionGenerateUnsaved')}</p>
              <div className="row">
                <BusyButton
                  type="button"
                  className="btn btn-primary btn-sm"
                  busy={save.isPending}
                  busyText={t('contratSaving')}
                  onClick={() => save.mutate(draft.trim())}
                >
                  {t('contratDescriptionGenerateSaveFirst')}
                </BusyButton>
                <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={generate}>
                  {t('contratDescriptionGenerateDiscard')}
                </button>
                <button type="button" className="btn btn-sm" disabled={save.isPending} onClick={() => setAsking(false)}>
                  {t('cancelEdit')}
                </button>
              </div>
            </div>
          ) : null}
        </>
      )}
    </section>
  )
}
