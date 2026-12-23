package io.github.vitthal4288264.camunda30.config;

import org.junit.jupiter.api.Test;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertSame;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Tenant ids of the client (day 27): the documented shape, a list for workers, and no value echoed in a message. */
class TenantSettingsTest {

    private static String problem(Map<String, String> env) {
        return assertThrows(ConfigurationException.class, () -> TenantSettings.load(env)).getMessage();
    }

    @Test
    void nothingSetMeansTheClientsOwnDefault() {
        assertSame(TenantSettings.NONE, TenantSettings.load(Map.of()));
        assertSame(TenantSettings.NONE, TenantSettings.load(Map.of("CAMUNDA_DEFAULT_TENANT_ID", " ",
                "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS", ",, ")));
        assertEquals("", TenantSettings.NONE.describe());
    }

    @Test
    void aTenantIdOfTheDocumentedShapeIsAccepted() {
        for (String tenant : List.of("acme", "tenant-a", "a.b_c-1", "T1", "x".repeat(31), "<default>")) {
            assertTrue(TenantSettings.isValid(tenant), tenant);
            assertEquals(tenant, TenantSettings.load(Map.of("CAMUNDA_DEFAULT_TENANT_ID", tenant)).defaultTenantId());
        }
    }

    @Test
    void aTenantIdThatBreaksTheRulesIsRefusedAndNotEchoed() {
        for (String tenant : List.of("x".repeat(32), "has space", "a/b", "a,b", "tenant:1", "<other>", "\u00fcber")) {
            assertFalse(TenantSettings.isValid(tenant), tenant);
            String message = problem(Map.of("CAMUNDA_DEFAULT_TENANT_ID", tenant));

            assertTrue(message.startsWith("CAMUNDA_DEFAULT_TENANT_ID is not a tenant id"), message);
            assertFalse(message.contains(tenant), message);
        }
    }

    @Test
    void aListIsSplitTrimmedAndKeptInOrder() {
        TenantSettings settings = TenantSettings.load(Map.of(
                "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS", " acme, globex ,,<default> "));

        assertEquals(List.of("acme", "globex", "<default>"), settings.workerTenantIds());
        assertEquals(null, settings.defaultTenantId());
        assertEquals("job tenants acme, globex, <default>", settings.describe());
    }

    @Test
    void aBadEntryOrARepeatedTenantInTheListIsRefused() {
        assertTrue(problem(Map.of("CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS", "acme,not valid"))
                .startsWith("CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS is not a tenant id"));
        assertEquals("CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS lists a tenant more than once",
                problem(Map.of("CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS", "acme,globex,acme")));
    }

    @Test
    void bothProblemsAreReportedTogether() {
        String message = problem(Map.of("CAMUNDA_DEFAULT_TENANT_ID", "bad id",
                "CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS", "also bad"));

        assertTrue(message.contains("CAMUNDA_DEFAULT_TENANT_ID is not a tenant id"), message);
        assertTrue(message.contains("CAMUNDA_DEFAULT_JOB_WORKER_TENANT_IDS is not a tenant id"), message);
    }

    @Test
    void theListIsCopiedSoLaterChangesDoNotReachTheSettings() {
        java.util.ArrayList<String> mutable = new java.util.ArrayList<>(List.of("acme"));
        TenantSettings settings = new TenantSettings(null, mutable);

        mutable.add("globex");

        assertEquals(List.of("acme"), settings.workerTenantIds());
    }
}
