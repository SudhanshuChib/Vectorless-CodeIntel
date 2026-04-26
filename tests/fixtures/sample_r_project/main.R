# main.R — orchestrator for the analytics pipeline
library(dplyr)
library(readr)
library(ggplot2)

source("src/utils.R")
source("src/model.R")

# Top-level pipeline
raw_data <- read_csv("data/raw.csv")
cleaned <- clean_data(raw_data)
write_csv(cleaned, "data/cleaned.csv")

model <- fit_model(cleaned)
predictions <- predict_model(model, cleaned)
write_csv(predictions, "data/predictions.csv")

print("Pipeline complete.")
