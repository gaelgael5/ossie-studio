/**
 * API REST des factures.
 */
@RestResource(urlMapping='/factures/*')
global with sharing class FactureRest {
    /** Rend une facture par son numéro. */
    @HttpGet
    global static Facture__c lire() {
        String numero = RestContext.request.requestURI.substringAfterLast('/');
        return [SELECT Id, Name FROM Facture__c WHERE Name = :numero LIMIT 1];
    }

    /** Crée une facture pour un compte. */
    @HttpPost
    global static Id creer(Id compteId, Decimal montant) {
        Facture__c facture = new Facture__c(Compte__c = compteId, Montant__c = montant);
        insert facture;
        return facture.Id;
    }

    @httpdelete
    global static void supprimer() {
        delete [SELECT Id FROM Facture__c WHERE Name = :RestContext.request.params.get('numero')];
    }
}
