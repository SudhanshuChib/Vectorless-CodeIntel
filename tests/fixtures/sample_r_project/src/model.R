# model.R — model training and prediction
library(DBI)

fit_model <- function(df) {
  lm(value ~ log_value, data = df)
}

predict_model <- function(model, df) {
  df$prediction <- predict(model, df)
  df
}

load_training_data <- function(con) {
  dbGetQuery(con, "SELECT user_id, value, label FROM training_data WHERE active = 1")
}

save_predictions <- function(con, predictions) {
  dbExecute(con, "INSERT INTO predictions (user_id, score) VALUES (?, ?)")
}
