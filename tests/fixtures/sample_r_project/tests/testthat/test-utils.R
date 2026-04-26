# test-utils.R
library(testthat)
source("../../src/utils.R")

test_that("clean_data drops NA rows", {
  df <- data.frame(value = c(1, 2, NA, 4))
  result <- clean_data(df)
  expect_equal(nrow(result), 3)
})

test_that("clean_data filters non-positive values", {
  df <- data.frame(value = c(-1, 0, 1, 2))
  result <- clean_data(df)
  expect_true(all(result$value > 0))
})
