@IsTest
private class FactureServiceTest {
    @TestSetup
    static void preparer() {
        insert new Account(Name = 'Client de test');
    }

    @isTest
    static void calculeLeTotal() {
        ACCOUNT client = [SELECT Id FROM Account LIMIT 1];
        FactureService service = new FactureService(client);
        System.assertEquals(0, service.calculerTotal(20));
    }

    static testMethod void ancienneSyntaxe() {
        System.assert(true);
    }

    public class Jeu {
        public account client;
    }
}
