idf_component_register(SRCS "main.c" "ml_runtime.c"
                    INCLUDE_DIRS "."
                    PRIV_REQUIRES esp_driver_i2c esp_wifi nvs_flash esp_netif esp_event esp_timer lwip
                                  esp_partition
                    )
