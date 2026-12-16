package com.example.shop.net

import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Path

// Made-up Retrofit interface for the profile builder tests (step 4c).
interface UsersApi {
    @GET("v1/users/{id}")
    suspend fun user(@Path("id") id: String): User

    @POST("/v1/orders")
    suspend fun order(): Order

    @GET("v1/users/{id}")
    suspend fun userAgain(@Path("id") id: String): User
}
