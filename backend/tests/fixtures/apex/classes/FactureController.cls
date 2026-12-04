/** Contrôleur des composants Lightning de facturation. */
public with sharing class FactureController {
    @AuraEnabled(cacheable=true)
    public static List<Facture__c> facturesDuCompte(Id compteId) {
        return FactureService.facturesDe(compteId, 50);
    }

    @InvocableMethod(label='Émettre des factures' description='Passe les factures au statut Émise.')
    public static void emettre(List<Demande> demandes) {
        // Appelé depuis un Flow.
    }

    /** Demande d'émission, reçue d'un Flow. */
    public class Demande {
        @AuraEnabled
        public String numero { get; set; }

        @InvocableVariable(required=true)
        public Id compteId;

        public FactureService.Ligne premiereLigne;
    }
}
