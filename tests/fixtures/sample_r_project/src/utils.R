# utils.R — data cleaning helpers
library(dplyr)
library(tidyr)

clean_data <- function(df) {
  df %>%
    drop_na() %>%
    filter(value > 0) %>%
    mutate(log_value = log(value))
}

normalize_columns <- function(df, cols) {
  for (c in cols) {
    df[[c]] <- (df[[c]] - mean(df[[c]])) / sd(df[[c]])
  }
  df
}

read_config <- function(path) {
  yaml::read_yaml(path)
}
