/**
 * Relance les factures impayées, chaque nuit.
 */
public without sharing class RelanceBatch implements Database.Batchable<SObject>, Schedulable {
    public Database.QueryLocator start(Database.BatchableContext contexte) {
        return Database.getQueryLocator('SELECT Id FROM Facture__c WHERE Envoyee__c = true');
    }

    public void execute(Database.BatchableContext contexte, List<facture__c> factures) {
        // Envoi des relances.
    }

    public void execute(SchedulableContext contexte) {
        Database.executeBatch(new RelanceBatch());
    }

    public void finish(Database.BatchableContext contexte) {}
}
