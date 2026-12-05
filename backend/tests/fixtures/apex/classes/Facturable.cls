/**
 * Ce qui peut être facturé.
 */
public interface Facturable {
    /** Calcule le total toutes taxes comprises. */
    Decimal calculerTotal(Decimal taux);
}
