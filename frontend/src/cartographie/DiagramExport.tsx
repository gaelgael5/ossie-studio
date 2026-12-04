import { useTranslation } from 'react-i18next'
import { api } from '../apiClient'
import type { DiagramExport } from '../apiClient'
import { ExportDialog } from './ExportDialog'
import type { ExportChoice } from './ExportDialog'
import { SEQUENCE_TAG, loadUrbanSequence } from './urbanSequence'
import type { SequenceElement } from './urbanSequence'
import { BPMN_TAG, loadUrbanBpmn } from './urbanBpmn'
import type { BpmnElement } from './urbanBpmn'

// Export d'une séquence ou d'un processus BPMN (epic fcb186f5, tickets d4cf683f et
// 9a7e6794) : la même fenêtre que pour un modèle (`ExportDialog`, formats annoncés par le
// serveur). Mermaid et PlantUML viennent du serveur ; le SVG est le dessin du composant
// (`urban-sequence`, `urban-bpmn`), que seul le navigateur sait produire.

export const FORMAT_SVG = 'svg'
type Kind = 'sequences' | 'processus'

/** Monte un élément hors écran (mis en page, invisible), le temps de `render`. */
export async function offscreen<E extends HTMLElement, T>(tag: string, render: (element: E) => Promise<T>): Promise<T> {
  const element = document.createElement(tag) as E
  element.style.cssText = 'position:fixed;left:-20000px;top:0;width:1200px;height:800px;visibility:hidden'
  document.body.append(element)
  try {
    return await render(element)
  } finally {
    // `Element.prototype.remove` : celui d'`urban-sequence` retire des items s'il reçoit
    // des identifiants (voir `SequenceElement.remove`), sans argument il quitte la page.
    Element.prototype.remove.call(element)
  }
}

/** Le SVG d'une séquence, par `exportSvg()` du composant (thème d'Ossie, styles intégrés). */
export async function renderSequenceSvg(spaceId: string, branchId: string, key: string): Promise<DiagramExport> {
  const content = await api.cartoSequenceContent(spaceId, branchId, key)
  await loadUrbanSequence()
  return offscreen<SequenceElement, DiagramExport>(SEQUENCE_TAG, async (element) => {
    element.readonly = true
    element.setSource({ mermaid: content.mermaid, extend: content.extend })
    const text = await element.exportSvg()
    const model = element.getModel()
    return {
      text,
      filename: `${key.toLowerCase()}.svg`,
      nodes: model.participants.length,
      connections: model.items.filter((i) => i.kind === 'message').length,
      skipped: {},
    }
  })
}

/** Le SVG d'un processus : le dessin du fichier (`bpmndi`) par `exportSvg()` d'urban-bpmn. */
export async function renderProcessSvg(spaceId: string, branchId: string, key: string): Promise<DiagramExport> {
  const content = await api.getCartoProcessContent(spaceId, branchId, key)
  await loadUrbanBpmn()
  return offscreen<BpmnElement, DiagramExport>(BPMN_TAG, async (element) => {
    element.readOnly = true
    await element.loadXml(content.content, { references: content.references })
    const text = await element.exportSvg()
    // Les compteurs de la fenêtre, comme pour Mermaid et PlantUML : tâches et passerelles,
    // flux de séquence, lus dans le fichier BPMN.
    const names = Array.from(new DOMParser().parseFromString(content.content, 'application/xml').getElementsByTagName('*')).map(
      (e) => e.localName,
    )
    return {
      text,
      filename: `${key.toLowerCase()}.svg`,
      nodes: names.filter((n) => /Task$|^task$|^callActivity$|^subProcess$|^transaction$|Gateway$/.test(n)).length,
      connections: names.filter((n) => n === 'sequenceFlow').length,
      skipped: {},
    }
  })
}

export function DiagramExportDialog({
  spaceId,
  branchId,
  kind,
  diagramKey,
  name,
  renderSvg,
  onClose,
}: {
  spaceId: string
  branchId: string
  kind: Kind
  diagramKey: string
  name: string
  renderSvg: (spaceId: string, branchId: string, key: string) => Promise<DiagramExport>
  onClose: () => void
}) {
  const { t } = useTranslation()
  return (
    <ExportDialog
      title={t(kind === 'sequences' ? 'exportSequenceTitle' : 'exportProcessTitle', { name })}
      queryKey={[`carto-${kind}`, spaceId, branchId, diagramKey]}
      loadFormats={() => api.cartoDiagramExportFormats(spaceId, branchId, kind)}
      loadExport={(choice: ExportChoice) =>
        choice.format === FORMAT_SVG
          ? renderSvg(spaceId, branchId, diagramKey)
          : api.exportCartoDiagram(spaceId, branchId, kind, diagramKey, choice)
      }
      onClose={onClose}
    />
  )
}
