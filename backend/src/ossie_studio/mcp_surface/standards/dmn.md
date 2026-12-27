# DMN decision (decision)

A DMN decision (XML, diagram included) detailing an object of the map, as Ossie expects it:
the logic of a business decision (decision requirements and decision tables).

Identity: `key` (uppercase letters, digits, dashes), the decision's own key, e.g. `DMN-REMISE`.
It is distinct from the key of the detailed object. The file is stored in
`cartographie/decisions/<key in lowercase>.dmn` (a path given by the agent is refused) and its
`definitions` id is set to this key.

Content — the DMN XML, **as text**:

- Standard DMN XML, versions **1.2 to 1.6** (model namespaces
  `http://www.omg.org/spec/DMN/20180521/MODEL/`, `https://www.omg.org/spec/DMN/20191111/MODEL/`,
  `https://www.omg.org/spec/DMN/20211108/MODEL/`, `https://www.omg.org/spec/DMN/20230324/MODEL/`,
  `https://www.omg.org/spec/DMN/20240513/MODEL/`; the screen's editor saves in DMN 1.6),
  **with its diagram** (`dmndi:DMNDI`, at least one `dmndi:DMNShape`): a file without diagram is
  refused. A file declaring XML entities is refused. Other tools' extensions are kept; FEEL
  expressions are text, never interpreted nor rewritten.
- **Attachment to the map**: Ossie's extension `<urban:reference cle="..." type="..."/>` inside
  `extensionElements`, namespace `https://github.com/gaelgael5/urban-bpmn/schema/1.0` (prefix
  `urban`, the same as for BPMN):
  - on `definitions`: the **detailed object**, whose type declares `x-details: dmn` (or `dmn` in
    its list; optional: a decision may stay unattached);
  - on an `inputData`, a `knowledgeSource`, a `decision` or a `businessKnowledgeModel`: any
    object of the map (not a relation). By convention a constraint, a principle or a
    representation is a `knowledgeSource`, any other object an `inputData`.
  Decision services and text annotations stay inside the file: no attachment. Every referenced
  key must exist in the map.
- **Description** of the decision: the standard `description`, first child of `definitions`
  (plain text, shown on the decision screen and on the card of the object it details). Keep it
  when rewriting the file; leave it out only to remove it.
- **Tags** of the decision: governed tags from the Governance vocabulary, in a
  `<urban:tags><urban:tag>finance</urban:tag></urban:tags>` container inside the
  `extensionElements` of `definitions`, next to its reference. A tag outside the vocabulary is
  refused (`diagram_tag_unknown`), except one already on the decision. Without the container the
  stored tags are kept; an empty `<urban:tags/>` removes them all.
- Refusals name the element in cause: `decision_not_dmn`, `decision_unreadable`,
  `decision_no_diagram`, `decision_reference_unknown`, `decision_detail_not_dmn`,
  `decision_input_data_not_allowed`, `decision_knowledge_source_not_allowed`,
  `decision_decision_not_allowed`, `decision_business_knowledge_model_not_allowed` (the element
  points to a relation). An object whose type the DMN customisation no longer admits is only a
  warning (`decision_<kind>_not_admitted`): the decision is saved and the warning is reported
  when it is read.
- Modify a decision with `patch_document` and XPath (`describe_standard xpath`): the prefixes
  `dmn:` and `dmndi:` designate the namespaces of the file's DMN version, even when the file
  writes the model without prefix; `dc:` and `di:` designate those of the DMN diagram
  (`dc:Bounds`, `di:waypoint`), whatever prefix the file gives them. Same prefixes in a fragment.

```yaml example
document_type: decision
identity: {key: DMN-REMISE}
content: |
  <?xml version="1.0" encoding="UTF-8"?>
  <definitions xmlns="https://www.omg.org/spec/DMN/20230324/MODEL/" xmlns:dmndi="https://www.omg.org/spec/DMN/20230324/DMNDI/" xmlns:dc="http://www.omg.org/spec/DMN/20180521/DC/" xmlns:urban="https://github.com/gaelgael5/urban-bpmn/schema/1.0" id="DMN-REMISE" name="Remise client" namespace="https://example.org/dmn/remise">
    <extensionElements><urban:reference cle="DEC-REMISE" type="decision"/></extensionElements>
    <decision id="Decision_1" name="Remise">
      <informationRequirement id="Req_1"><requiredInput href="#Input_1"/></informationRequirement>
      <decisionTable id="Table_1">
        <input id="In_1" label="Montant"><inputExpression id="Expr_1" typeRef="number"><text>montant</text></inputExpression></input>
        <output id="Out_1" name="remise" typeRef="number"/>
        <rule id="Rule_1"><inputEntry id="E_1"><text>&gt;= 1000</text></inputEntry><outputEntry id="O_1"><text>0.1</text></outputEntry></rule>
      </decisionTable>
    </decision>
    <inputData id="Input_1" name="Commande">
      <extensionElements><urban:reference cle="OBJ-COMMANDE" type="document-metier"/></extensionElements>
    </inputData>
    <dmndi:DMNDI>
      <dmndi:DMNDiagram id="Diagram_1">
        <dmndi:DMNShape id="Decision_1_di" dmnElementRef="Decision_1"><dc:Bounds x="160" y="100" width="180" height="80"/></dmndi:DMNShape>
        <dmndi:DMNShape id="Input_1_di" dmnElementRef="Input_1"><dc:Bounds x="187" y="260" width="125" height="45"/></dmndi:DMNShape>
      </dmndi:DMNDiagram>
    </dmndi:DMNDI>
  </definitions>
```
