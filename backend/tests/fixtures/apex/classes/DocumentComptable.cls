/**
 * @description Pièce comptable : ce que partagent factures et avoirs.
 * @group Comptabilité
 */
public abstract class DocumentComptable {
    public String numero { get; set; }
    public abstract Decimal total();
}
