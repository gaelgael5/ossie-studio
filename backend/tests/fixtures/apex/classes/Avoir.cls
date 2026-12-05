/** Avoir émis sur une facture. */
public virtual class Avoir extends DOCUMENTCOMPTABLE {
    public Schema.Account client;
    /** Compte qui règle l'avoir. */
    public ACCOUNT payeur;
    public facture__C origine { get; set; }
    public Set<String> motifs;
    public Map<String, List<FactureService.Ligne>> lignesParMotif;
    public Object brut;
    public SObject enregistrement;
    public Time heure;
    public Long numeroInterne;
    public Double taux;
    public transient Blob apercu;
}
