/**
 * Service de facturation : calcule et enregistre les factures
 * d'un client.
 *
 * @author Équipe facturation
 */
public with sharing class FactureService implements Facturable {
    /** Préfixe des numéros de facture. */
    public static final String PREFIXE = 'F-';

    /** Client facturé. */
    public account Client { get; set; }

    /**
     * Facture en cours de calcul.
     */
    public Facture__c facture;

    /** Lignes de la facture. */
    public List<Ligne> lignes { get; private set; }

    /** Contacts du client, par identifiant. */
    public Map<Id, CONTACT> contactsParId;

    /** Statut courant. */
    public StatutFacture statut { get; set; }

    public Decimal totalHT, totalTTC;

    public Date[] echeances;

    // Commentaire ordinaire : ce n'est pas de la documentation.
    public Boolean envoyee;

    @TestVisible
    private Integer compteur = 0;

    Datetime derniereRelance;

    public FactureService(Account client) {
        this.Client = client;
        this.lignes = new List<Ligne>();
    }

    /**
     * Calcule le total toutes taxes comprises.
     *
     * @param taux taux de TVA, en pourcentage
     * @return le total TTC
     */
    public Decimal calculerTotal(Decimal taux) {
        Decimal total = 0;
        for (Ligne ligne : lignes) {
            total += ligne.montant * ligne.quantite;
        }
        return total * (1 + taux / 100);
    }

    /** Factures d'un compte, les plus récentes d'abord. */
    public static List<Facture__c> facturesDe(Id compteId, Integer limite) {
        return [SELECT Id, Name FROM Facture__c WHERE Compte__c = :compteId LIMIT :limite];
    }

    protected virtual void journaliser(String message) {
        System.debug(message);
    }

    private void incrementer() {
        compteur++;
    }

    /** Une ligne de facture. */
    public class Ligne {
        /** Libellé de la ligne. */
        public String libelle { get; set; }
        public Decimal montant { get; set; }
        public Integer quantite;

        public Ligne(String libelle, Decimal montant) {
            this.libelle = libelle;
            this.montant = montant;
            this.quantite = 1;
        }
    }

    /** Erreur de facturation. */
    public class FactureException extends Exception {}
}
