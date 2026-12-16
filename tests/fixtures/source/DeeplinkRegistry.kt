package com.example.shop.deeplink

import com.example.shop.HomeActivity
import com.example.shop.cards.AddCardActivity
import com.example.shop.usage.UsageActivity

// Made-up registry for the profile builder tests (step 4c). It names no real app.
object DeeplinkRegistry {
    val screens = listOf(
        ScreenInfo(screenIdentifier = "MyUsage", cls = UsageActivity::class.java, searchName = "My usage"),
        ScreenInfo(screenIdentifier = "Home", cls = HomeActivity::class.java, searchName = "Home page"),
        ScreenInfo(screenIdentifier = "Plans", cls = HomeActivity::class.java, searchName = "Plans and offers"),
        ScreenInfo(screenIdentifier = "AddCard", cls = AddCardActivity::class.java, extras = mapOf("mode" to "card", "step" to "1"), searchName = "Add a card"),
        ScreenInfo(screenIdentifier = "myusage", cls = UsageActivity::class.java, searchName = "My usage again"),
    )
}
