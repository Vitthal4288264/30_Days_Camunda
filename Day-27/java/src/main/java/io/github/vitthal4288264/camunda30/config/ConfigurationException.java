package io.github.vitthal4288264.camunda30.config;

/** A setting is missing, contradicts another one or cannot be read. The message never contains a secret. */
public class ConfigurationException extends RuntimeException {

    private static final long serialVersionUID = 1L;

    public ConfigurationException(String message) {
        super(message);
    }
}
